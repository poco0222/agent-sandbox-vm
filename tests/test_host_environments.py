"""Isolated Mac deployment exercises. No system handlers, personal profiles or public network."""
from hashlib import sha256
import ipaddress
import io
import tempfile
from contextlib import redirect_stdout, redirect_stderr
import json
import os
import plistlib
from pathlib import Path
import shlex
import subprocess
import unittest
from unittest.mock import patch

from test_vm_web import ConsoleTestCase
from native import environments as envs, links, runtime
from host_fixture import MacFixture, snapshot
from vmsetup import engine, hosts, local


MIHOMO = os.environ.get('ASVM_TEST_MIHOMO')


class UsageProxyTests(unittest.TestCase):
    def test_usage_requires_verified_egress_and_stable_listener_without_cli(self):
        settings = {'name': 'fixture', 'config': 'fixture', 'tools': {'ruby': '', 'nc': ''}}
        with tempfile.TemporaryDirectory() as root, patch.object(runtime, 'isolated_config') as config, \
                patch.object(runtime, 'check_listener') as listener, patch.object(runtime, 'check_proxy') as verify, \
                patch.object(runtime, 'network_notice', return_value='notice'), \
                redirect_stdout(io.StringIO()) as out, redirect_stderr(io.StringIO()) as err:
            account = Path(root) / 'account'
            config.return_value = (None, account, None, 3210, None, 'fixture')
            query = lambda: runtime.isolated_main(settings, ['usage-proxy'])
            with self.assertRaises(runtime.SetupError):
                query()
            self.assertFalse(account.exists())
            account.mkdir(mode=0o700)
            verify.side_effect = runtime.SetupError('denied')
            with self.assertRaises(runtime.SetupError):
                query()
            verify.side_effect = None
            listener.return_value.require.side_effect = [1, 2, 3, 3]
            with self.assertRaises(runtime.SetupError):
                query()
            self.assertEqual(out.getvalue(), '')
            query()
            self.assertEqual(json.loads(out.getvalue()), {'configDir': str(account), 'port': 3210})
            self.assertEqual(err.getvalue(), '')


class HostCase(ConsoleTestCase):
    def mock(self, context):
        self.addCleanup(context.stop)
        return context.start()

    def setUp(self):
        super().setUp()
        self.mac = mac = MacFixture(self)
        self.mock(patch.dict(os.environ, mac.env, clear=True))
        self.pin_fixture()
        self.mock(patch.object(local.deps, 'supported', return_value=True))
        self.mock(patch.object(local.install, 'SOURCE', mac.repo / 'native'))
        self.mock(patch.object(hosts.guest, 'ROOT', mac.repo))
        self.mock(patch.object(local.clash, 'require_verge_closed'))
        self.mock(patch.object(runtime, 'user_processes', return_value=[]))
        self.live = self.mock(patch.object(runtime, 'live_network'))
        # Inject the same synthetic controller at the I/O boundary of the isolated -I launcher.
        source = mac.repo / 'native/runtime.py'
        source.write_text(source.read_text().replace("if __name__ == '__main__':", '''
def live_network(home, *args):
    return json.loads((home / "controller.json").read_bytes())

if __name__ == '__main__':'''))
        self.mock(patch.object(runtime, 'check_socket'))
        self.mock(patch.object(runtime, 'check_proxy'))
        self.mock(patch.object(runtime, 'ipv6_probe', return_value='closed'))
        self.mock(patch('vmsetup.acceptance.local_route',return_value='absent'))
        self.path_probe = self.mock(patch('vmsetup.network_probe.host_ipv4',return_value=('pass',True,False)))
        self.root_probe = self.mock(patch('vmsetup.browser_probe.root',return_value=(42,(7,1))))
        self.handler = self.mock(patch.object(links, 'default_handler', return_value=()))
        self.mock(patch.object(links, 'set_handler', side_effect=lambda item: setattr(self.handler, 'return_value', item)))
        def link_app(host, tools):
            mac.write(host.handler / 'Contents/Info.plist', 'fixture')
            (host.state / 'handler.sha256').write_bytes(envs.handler_digest(host.handler))
            (host.state / 'handler.sha256').chmod(0o600)
        self.app = self.mock(patch.object(envs, 'install_handler', side_effect=link_app))
        mac.write(mac.effective.parent / 'config.yaml', 'mixed-port: 7897\nmode: rule\nipv6: false\n')
        self.network = {'proxy-groups': [{'name': '示例出口', 'type': 'select', 'proxies': ['示例节点']},
                                         {'name': '无可用节点', 'type': 'select', 'proxies': ['DIRECT']}],
                        'proxies': [{'name': '示例节点', 'type': 'http', 'server': '192.0.2.12', 'port': 443}],
                        'rules': runtime.required_rules() + ['MATCH,DIRECT'], 'tun': {'enable': True}, 'ipv6': False}
        # Use a block mapping so the original merge extension can be edited offline.
        mac.write(mac.subscription, ''.join(k + ': ' + json.dumps(v, ensure_ascii=False) + '\n'
                                            for k, v in self.network.items()))
        self.network['listeners'] = []
        self.effective()

    def pin_fixture(self):
        digest = sha256((self.mac.bin / 'claude').read_bytes()).hexdigest()
        self.mock(patch.dict(local.deps.DOWNLOADS, {local.deps.CLI: ('fixture', digest)}))

    def effective(self):
        self.mac.write(self.mac.effective, json.dumps(self.network, ensure_ascii=False))
        rules = []
        for rule in self.network['rules']:
            kind, *parts = rule.split(',')
            rules.append(dict(type=kind.replace('-', '').replace('IPCIDR6', 'IPCIDR'),
                              payload=parts[0] if kind != 'MATCH' else '', proxy=parts[1] if kind != 'MATCH' else parts[0]))
        proxies = {item['name']: {'type': item['type'], 'dialer-proxy': item.get('dialer-proxy', '')}
                   for item in self.network['proxies']}
        for item in self.network['proxy-groups']:
            choices = item['proxies']
            proxies[item['name']] = dict(type='Selector', now=choices[0], all=choices)
        self.live.return_value = ((42, 0, 'fixture', None, 3, 4), dict(mode='rule', tun={'enable': True}, ipv6=False),
                                  rules, proxies)
        self.mac.write(self.mac.home / 'controller.json', json.dumps(self.live.return_value))

    def original(self):
        mac = self.mac
        mac.write(mac.config, 'LOCAL_PROXY_PORT=17898\nEXPECTED_EXIT_IP=203.0.113.8\n')
        mac.write(mac.entry, '#!/bin/sh\n' + local.install.MARKER + '\n# ' + json.dumps(str(mac.config)) + '\n', 0o700)
        mac.write(mac.home / '.config/claude-env-ny/config.env',
                  'EXPECTED_PROXY_GROUP=示例出口\nLOCAL_PROXY_PORT=17899\nEXPECTED_EXIT_IP=203.0.113.8\n'
                  'CHROME_DATA_DIR="$HOME/Chrome-Test"\nCHROME_APP_DIR="$HOME/Applications"\n'
                  'CLAUDE_CONFIG_DIR="$HOME/.dedicated"\n')
        (mac.home / '.dedicated').mkdir(mode=0o700)
        folder = mac.home / 'DevTools/tools/claude-env-ny/bin'
        entry = folder / 'claude-env-ny'
        mac.write(entry, '# CLAUDE_CONFIG_DIR EXPECTED_PROXY_GROUP check_listener_and_exit os.execve\nexit 99\n', 0o700)
        mac.write(folder / 'claude-ny', '#!/bin/sh\nexec ' + shlex.quote(str(entry)) + ' cc "$@"\n', 0o700)
        self.handler.return_value = (str(folder.parent / 'Claude Code NY URL Handler.app'), 'org.example.ny')
        app = Path(self.handler.return_value[0])
        (app/'Contents').mkdir(parents=True)
        (app/'Contents/Info.plist').write_bytes(plistlib.dumps(dict(CFBundleIdentifier=self.handler.return_value[1])))
        runtime.webrtc(mac.home / 'Chrome-Test', seed=True)
        for port in (17898, 17899):
            self.add_listener(port)
        self.effective()

    def add_listener(self, port):
        self.network['listeners'].append({'type': 'mixed', 'listen': '127.0.0.1', 'port': port, 'proxy': '示例出口'})

    def request_for(self, name, resume=False):
        groups = self.post('local/options')['groups']
        self.assertEqual([row['label'] for row in groups], ['示例出口'])
        return {'name': name, 'choice_id': groups[0]['value'], 'resume': resume, 'egress_ip': '203.0.113.8'}

    def run_stage(self, plan):
        self.post('local/run', {'ticket': plan['ticket'], 'maintenance': plan['maintenance']}, expected=202)
        self.server.thread.join(12)
        self.assertFalse(self.server.thread.is_alive())
        return self.post('local/status')

    def deploy(self, name):
        request = self.request_for(name)
        before = snapshot(self.mac.home)
        first = self.post('local/preview', request)
        self.assertTrue(first['maintenance'])
        self.post('local/run', {'ticket': first['ticket'], 'maintenance': False}, expected=409)
        self.assertEqual(before, snapshot(self.mac.home))
        pause = self.run_stage(first)
        self.assertEqual(pause['state'], 'action_required', pause)
        request['resume'] = True
        waiting = self.post('local/preview', request)
        self.assertEqual(waiting['action'], 'reload')
        self.add_listener(first['port'])
        self.effective()
        last = self.post('local/preview', request)
        self.assertEqual(last['action'], 'publish')
        self.assertEqual(last['port'], first['port'])
        result = self.run_stage(last)
        self.assertEqual(result['state'], 'complete', result)
        return envs.managed(self.mac.home, name)


class EnvironmentTests(HostCase):
    def test_maintenance_preview_drift_remove_repair_and_replay(self):
        host = self.deploy('work')
        body = {'kind': 'host', 'name': 'work', 'remove': True}
        self.post('maintenance/preview', {**body, 'name': 'ny'}, expected=409)
        before = host.config.read_bytes()
        remove = self.post('maintenance/preview', body)
        self.assertIn('移除 claude-work', remove['changes'])
        confirm = {'ticket': remove['ticket'], 'confirmed': True}
        self.post('maintenance/apply', {**confirm, 'confirmed': False}, expected=409)
        host.launcher.touch()
        self.post('maintenance/apply', confirm, expected=409)
        self.assertTrue(host.inspect())
        confirm['ticket'] = self.post('maintenance/preview', body)['ticket']
        self.post('maintenance/apply', confirm)
        self.post('maintenance/apply', confirm, expected=409)
        self.assertFalse(any(p.exists() for p in (host.entry, host.launcher, host.app)))
        self.assertEqual(host.config.read_bytes(), before)
        self.assertTrue(self.post('local/list')['hosts'][0]['retired'])
        for path in runtime.isolated_paths(self.mac.home, 'work')[:2]:
            self.assertTrue(path.is_dir())
        body['remove'] = False
        confirm['ticket'] = self.post('maintenance/preview', body)['ticket']
        self.post('maintenance/apply', confirm)
        self.assertTrue(host.inspect() and host.registered())
        self.assertEqual(self.post('maintenance/preview', body)['changes'], [])
        host.launcher.write_text('foreign')
        self.post('maintenance/preview', body, expected=409)
        self.assertEqual(host.launcher.read_text(), 'foreign')

    def test_coexist_without_subscription_and_reject_foreign(self):
        self.original()
        self.mac.subscription.unlink()
        before = snapshot(self.mac.home)
        rows = self.post('local/list')['hosts']
        self.assertEqual([(item['kind'], item['ready']) for item in rows], [('ny', True)])
        self.assertTrue(rows[0]['default'])
        self.post('local/verify', {'name': 'kit'}, expected=404)
        self.assertTrue(rows[0]['checks']['reject'])
        self.assertIsNone(rows[0]['online'])
        runtime.check_proxy.assert_not_called()
        self.post('local/verify', {'name': 'ny'},expected=409)
        self.assertTrue(self.post('local/verify', {'name': 'ny','confirmed':True})['online'])
        self.assertEqual(before, snapshot(self.mac.home))
        self.post('local/options', expected=422)
        self.mac.write(Path(rows[0]['launcher']), '#!/bin/sh\nexit 1\n', 0o700)
        self.assertNotIn('launcher', self.post('local/list')['hosts'][0])
        self.post('local/preview', {'name':'ny', 'resume':True}, expected=400)

    def test_legacy_conflicts_only(self):
        self.original()
        request = self.request_for('fresh')
        port = self.post('local/preview', request)['port']
        config = self.mac.config.read_text()
        self.mac.write(self.mac.config, config.replace('17898', str(port)))
        self.assertNotEqual(self.post('local/preview', request)['port'], port)
        profile = runtime.isolated_paths(self.mac.home, 'fresh')[0]
        self.mac.write(self.mac.config, config + f'CHROME_DATA_DIR="{profile}"\n')
        self.post('local/preview', request, expected=422)
        alternate = self.mac.home / 'historical.env'
        self.mac.config.rename(alternate)
        self.mac.write(self.mac.entry, '#!/bin/sh\n' + local.install.MARKER + '\n# ' +
                       json.dumps(str(alternate)) + '\nexit 99\n', 0o700)
        self.post('local/preview', request, expected=422)
        self.mac.write(self.mac.config, 'broken')
        self.mac.write(self.mac.entry, 'foreign', 0o700)
        self.assertEqual([r['name'] for r in self.post('local/list')['hosts']], ['ny'])
        self.deploy('fresh')
        self.assertEqual(self.mac.config.read_text(), 'broken')
        self.assertEqual(self.mac.entry.read_text(), 'foreign')

    def test_env_is_reserved_before_preview_or_publish(self):
        request = self.request_for('env')
        before = snapshot(self.mac.home)
        for resume in (True, False):
            message = self.post('local/preview', {**request, 'resume': resume}, expected=400)
            self.assertIn('team-1', message['error'])
        with self.assertRaises(runtime.SetupError):
            envs.managed(self.mac.home, 'env')
        host = envs.managed(self.mac.home, 'other')
        collision = envs.Host('env', host.config, host.entry, host.entry, host.state)
        with self.assertRaises(runtime.SetupError):
            envs.publish(collision, {}, 41000, request['egress_ip'], 'sample')
        self.assertEqual(before, snapshot(self.mac.home))

    def test_real_multi_environment_publish_and_resume(self):
        self.original()
        first = self.deploy('blue')
        second = self.deploy('green')
        self.assertNotEqual(first.data()[3], second.data()[3])
        self.assertNotEqual(first.data()[0], second.data()[0])
        self.assertNotEqual(first.data()[1], second.data()[1])
        for host in (first, second):
            self.assertTrue(host.inspect())
            self.assertTrue(runtime.webrtc(host.data()[0]))
            self.assertEqual(host.data()[1].stat().st_mode & 0o777, 0o700)
            status = local.status(host.name)
            self.assertEqual(status['state'], 'complete')
            self.assertNotIn('203.0.113', json.dumps(status))
            self.assertNotIn('示例出口', (host.state / 'owner.json').read_text())
        rows = self.post('local/list')['hosts']
        self.assertTrue(all(item['ready'] for item in rows))
        self.assertNotIn('203.0.113', json.dumps(rows))
        self.app.assert_not_called()
        self.post('local/preview', self.request_for('green'), expected=422)
        config = first.config.read_bytes()
        account = first.data()[1]
        self.mac.write(account / 'preserve', 'untouched')
        resume = self.post('local/preview', {'name':'blue', 'resume':True})
        self.assertEqual(self.run_stage(resume)['state'], 'complete')
        self.assertEqual(first.config.read_bytes(), config)
        self.assertEqual((account / 'preserve').read_text(), 'untouched')
        self.mac.write(first.launcher, 'foreign')
        self.post('local/preview', {'name':'blue', 'resume':True}, expected=422)

    def test_interrupted_and_policy_drift(self):
        request = self.request_for('red')
        plan = self.post('local/preview', request)
        self.assertEqual(self.run_stage(plan)['state'], 'action_required')
        host = envs.managed(self.mac.home, 'red')
        engine._write_progress(self.mac.state / 'web/red', {'name':'red','step':'exit','state':'running','code':'exit'})
        self.assertEqual(self.post('local/list')['hosts'][0]['last']['state'], 'action_required')
        self.add_listener(plan['port'])
        self.network['rules'].insert(0, 'DOMAIN,api.anthropic.com,DIRECT')
        self.effective()
        request.update(resume=True)
        self.post('local/preview', request, expected=422)
        self.network['rules'].pop(0)
        self.effective()
        preview = self.post('local/preview', request)
        self.network['listeners'][0]['proxy'] = 'another'
        self.effective()
        self.assertEqual(self.run_stage(preview)['state'], 'failed')
        self.assertFalse(host.config.exists())
        self.assertFalse(host.launcher.exists())

    def test_new_user_can_prepare_apps_first(self):
        self.mac.subscription.unlink()
        (self.mac.chrome / 'Contents/MacOS/Google Chrome').unlink()
        self.assertTrue(self.post('local/options')['dependencies'])
        preview = self.post('local/preview', {'dependencies':True})
        self.assertEqual(preview['package'], local.deps.CHROME)
        self.post('local/run', {'ticket':preview['ticket'], 'maintenance':False}, expected=409)
        self.assertFalse(self.mac.config.exists())

    def test_collision_before_writing(self):
        request = self.request_for('four')
        first = self.post('local/preview', request)
        with patch.object(hosts, 'reserved', return_value={first['port']}):
            self.assertNotEqual(self.post('local/preview', request)['port'], first['port'])
        profile = runtime.isolated_paths(self.mac.home, 'four')[0]
        self.mac.write(profile / 'Default/Preferences', '{}')
        self.post('local/preview', request, expected=422)
        self.assertNotIn('示例出口', json.dumps(first))
        self.post('local/preview', {**request, 'port':'12345'}, expected=400)
        self.post('local/preview', {**request, 'choice_id':'f'*64}, expected=422)

    def test_cli_changed_after_publication_blocks_launch_and_allows_repair(self):
        host = self.deploy('repair')
        cli = self.mac.bin / 'claude'
        good = cli.read_bytes()
        cli.write_text('#!/bin/sh\nexit 0\n')
        row = self.post('local/list')['hosts'][0]
        self.assertFalse(row['ready'])
        self.assertTrue(row['resume'])
        self.assertTrue(self.post('local/options', {'resume':host.name})['dependencies'])
        self.post('terminal', dict(kind='host', name=host.name, confirmed=True), expected=409)
        env = {**self.mac.env, 'PROXY_URL':runtime.proxy_url(host.data()[3])}
        for args in (['cc', '--version'], ['cc', 'check'], ['cc', 'env'], ['status', '--no-network'],
                     ['cc', '--handle-uri', 'claude-cli://open?repo=foo']):
            result = subprocess.run([host.entry, *args], env=env, capture_output=True, text=True, timeout=10)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn('2.1.332', result.stderr)
        self.mac.write(local.deps.cli_destination(), good.decode(), 0o700)
        self.assertFalse(self.post('local/list')['hosts'][0]['ready'])
        plan = self.post('maintenance/preview', {'kind':'host', 'name':host.name, 'remove':False})
        self.post('maintenance/apply', {'ticket':plan['ticket'], 'confirmed':True})
        self.assertTrue(self.post('local/list')['hosts'][0]['ready'])

    def test_launcher_environment_and_terminal(self):
        self.mac.write(self.mac.bin / 'claude', '#!/bin/sh\nexec "$TEST_PYTHON" -I -B -c '
                       + shlex.quote("import os,json,sys;print(json.dumps([dict(os.environ),sys.argv[1:]]))") + ' "$@"\n', 0o700)
        self.pin_fixture()
        host = self.deploy('red')
        profile, account, _, port, _, _ = host.data()
        env = {**self.mac.env, 'PROXY_URL': runtime.proxy_url(port), 'ANTHROPIC_API_KEY':'fake',
               'DISABLE_UPDATES':'0', 'DISABLE_AUTOUPDATER':'0',
               'CLAUDE_CODE_OAUTH_TOKEN':'fake', 'CLAUDE_CODE_ENTRYPOINT':'orca', 'ALL_PROXY':'bogus', 'OPENAI_API_KEY':'fake',
               'CLAUDE_CONFIG_DIR':'/bad', 'CLAUDE_ENV_CONFIG':'/bad', 'CLAUDE_BIN':'/bad'}
        def run(*args):
            return subprocess.run([str(host.launcher), *args], capture_output=True, text=True, env=env, timeout=10)
        for flags in (['status', '--no-network'], ['status']):
            start = len(self.mac.calls())
            status = subprocess.run([host.entry, *flags], capture_output=True, text=True, env=env, timeout=10)
            self.assertEqual(status.returncode, 0, status.stderr)
            tools = [name for name, *_ in self.mac.calls()[start:]]
            self.assertEqual('curl' in tools, '--no-network' not in flags)
        for flags in (['status'], ['cc','check']):
            failed = subprocess.run([host.entry, *flags], capture_output=True, text=True,
                                    env={**env,'V6_STATUS':'35'}, timeout=10)
            self.assertNotEqual(failed.returncode,0)
            self.assertIn('TLS',failed.stderr)
        result = run('hello')
        self.assertEqual(result.returncode, 0, result.stderr)
        actual, argv = json.loads(result.stdout)
        self.assertEqual(argv, ['hello'])
        self.assertEqual(actual['CLAUDE_CONFIG_DIR'], str(account))
        exports = run('env').stdout
        for flag in ('DISABLE_UPDATES', 'DISABLE_AUTOUPDATER'):
            self.assertEqual(actual[flag], '1')
            self.assertIn(flag + '=1', exports)
        for action in ('update', 'upgrade', 'install'):
            self.assertNotEqual(run(action).returncode, 0)
        self.assertEqual(actual['CLAUDE_CODE_ENTRYPOINT'], 'orca')
        self.assertEqual(actual['HTTPS_PROXY'], runtime.proxy_url(port))
        self.assertFalse({'ALL_PROXY', 'OPENAI_API_KEY', 'ANTHROPIC_API_KEY', 'CLAUDE_CODE_OAUTH_TOKEN', 'CLAUDE_BIN'} & actual.keys())
        uri = 'claude-cli://open?repo=foo%2Fbar'
        result = run('--handle-uri', uri)
        self.assertEqual(result.returncode, 0, result.stderr)
        routed, argv = json.loads(result.stdout)
        self.assertEqual(argv, ['--handle-uri', uri])
        self.assertTrue(Path(routed['PATH'].split(':')[0], 'open').is_file())
        for value in ('file:///etc/passwd', 'claude-cli://open?cmd=sh', uri + '%0A', uri + '&repo=oops'):
            self.assertNotEqual(run('--handle-uri', value).returncode, 0)
        self.assertTrue(profile.exists())
        command = '"/bin/test --deep-link-origin ui"'
        for tool, args in (('open', ['-na','Terminal','--args','/bin/test','--deep-link-origin','ui']),
                           ('osascript', ['-e', 'do script ' + command])):
            target = links.terminal_command(tool, args, str(host.launcher), '/bin/test')
            self.assertEqual(shlex.split(target[-1]), [str(host.launcher), '--deep-link-origin', 'ui'])
        for args in (['-na','Terminal','--args','/bin/sh','--deep-link-origin'],
                     ['-na','Terminal','--args','/bin/test','--deep-link-origin','--settings']):
            with self.assertRaises(ValueError):
                links.terminal_command('open', args, '/launcher', '/bin/test')

    def take_over(self, host):
        ticket = self.post('local/link-preview', dict(name=host.name, restore=False))['ticket']
        self.post('local/link', dict(ticket=ticket, confirmed=True))
        self.assertEqual(self.handler.return_value, envs.link_target(host))

    def test_restore_without_commands_or_application(self):
        self.original()
        host = self.deploy('restore')
        prior = self.handler.return_value
        action = dict(name=host.name, restore=True)
        for missing in (False, True):
            self.take_over(host)
            if missing:
                host.launcher.unlink()
                host.entry.unlink()
                (self.mac.bin / 'claude').unlink()
                host.app.rename(self.mac.tmp / 'saved.app')
            else:
                host.launcher.chmod(0o600)
            row = next(h for h in self.post('local/list')['hosts'] if h['name']==host.name)
            self.assertTrue(row['default'] and row['restore'])
            self.assertFalse(row['ready'])
            self.post('local/link-preview',dict(action,restore=False),expected=422)
            self.post('terminal',dict(kind='host',name=host.name,confirmed=True),expected=409)
            with patch.object(local.install,'installed_tools',side_effect=AssertionError), \
                    patch.object(local.deps,'fetch',side_effect=AssertionError):
                ticket = self.post('local/link-preview',action)['ticket']
                self.post('local/link',dict(ticket=ticket,confirmed=True))
            self.assertEqual(self.handler.return_value,prior)
            if not missing:
                host.launcher.chmod(0o700)

    def test_restore_rejects_uncertain_record_and_drift(self):
        self.original()
        host = self.deploy('receipt')
        prior = self.handler.return_value
        self.take_over(host)
        record = host.state / 'previous.json'
        action = dict(name=host.name, restore=True)
        def denied():
            row = next(h for h in self.post('local/list')['hosts'] if h['name']==host.name)
            self.assertFalse(row['restore'])
            self.post('local/link-preview',action,expected=422)
        for value in ({}, '', [prior[0]], [prior[0],0], [prior[0],'wrong.id'], ['relative.app','x'],
                      [prior[0],'bad id'], [prior[0],prior[1],'extra'], [str(self.mac.tmp),'x']):
            record.write_text(json.dumps(value))
            denied()
        record.write_text(json.dumps(prior))
        info = Path(prior[0]) / 'Contents/Info.plist'
        valid = info.read_bytes()
        info.write_bytes(b'<?xml version="1.0"?><plist>')
        denied()
        info.write_bytes(valid)
        record.chmod(0o644)
        denied()
        record.chmod(0o600)
        host.state.chmod(0o755)
        denied()
        host.state.chmod(0o700)
        for path in (record, host.owner, info):
            ticket = self.post('local/link-preview',action)['ticket']
            path.touch()
            self.post('local/link',dict(ticket=ticket,confirmed=True),expected=422)
            self.assertEqual(self.handler.return_value,envs.link_target(host))
        ticket = self.post('local/link-preview',action)['ticket']
        self.handler.return_value = (str(host.handler),'other.id')
        self.post('local/link',dict(ticket=ticket,confirmed=True),expected=422)
        denied()
        self.handler.return_value = envs.link_target(host)
        ticket = self.post('local/link-preview',action)['ticket']
        def fail(target):
            self.handler.return_value = target
            if target == prior:
                raise ValueError
        with patch.object(links,'set_handler',side_effect=fail):
            self.post('local/link',dict(ticket=ticket,confirmed=True),expected=422)
        self.assertEqual(self.handler.return_value,envs.link_target(host))

    def test_unregister_requires_owned_link_handler(self):
        host = self.deploy('empty')
        self.take_over(host)
        action = dict(name=host.name, restore=True)
        host.entry.unlink()
        (self.mac.bin / 'claude').unlink()
        with patch.object(links,'unregister',side_effect=lambda *_: setattr(self.handler,'return_value',())) as remove:
            ticket = self.post('local/link-preview',action)['ticket']
            self.mac.write(host.handler / 'keep','unknown')
            self.post('local/link',dict(ticket=ticket,confirmed=True),expected=422)
            self.assertFalse(self.post('local/list')['hosts'][0]['restore'])
            self.post('local/link-preview',action,expected=422)
            remove.assert_not_called()
            (host.handler/'keep').unlink()
            ticket = self.post('local/link-preview',action)['ticket']
            self.post('local/link',dict(ticket=ticket,confirmed=True))
            remove.assert_called_once_with(host.handler,local.install.LSREGISTER)

    @unittest.skipUnless(hasattr(os.stat_result, 'st_birthtime'), 'macOS birth time')
    def test_registration_survives_device_renumbering_but_not_replacement(self):
        host = self.deploy('work')
        receipt, original = local.install.app_receipt(host.app, host.state)
        stat = Path.stat

        def renumber(path, *args, **kwargs):
            info = stat(path, *args, **kwargs)
            return unittest.mock.Mock(wraps=info, st_dev=info.st_dev + 2, st_ino=info.st_ino,
                                      st_birthtime=info.st_birthtime) if path in (host.app, host.state) else info

        with patch.object(Path, 'stat', renumber):
            self.assertEqual(local.install.app_receipt(host.app, host.state)[1], original)
        legacy = str(host.app.stat().st_dev).encode() + b':' + original.split(b':', 1)[1]
        receipt.write_bytes(legacy)
        self.assertTrue(host.registered())
        with patch.object(Path, 'stat', renumber):
            expected = local.install.app_receipt(host.app, host.state)[1]
            self.assertFalse(local.install.registration_matches(host.app, legacy, expected))
        receipt.write_bytes(original)
        launch = host.app / 'Contents/MacOS/launch'
        saved = host.state / 'saved-launch'
        launch.rename(saved)
        self.mac.write(launch, saved.read_text(), 0o700)
        self.assertFalse(host.registered())
        self.assertEqual(receipt.read_bytes(), original)

    def test_modified_application_is_never_adopted(self):
        host = self.deploy('foreign')
        receipt, _ = local.install.app_receipt(host.app,host.state)
        info = host.app / 'Contents/Info.plist'
        raw = info.read_bytes()
        extra = host.app / 'Contents/MacOS/keep'
        body = dict(kind='host',name=host.name,remove=False)
        for mutation in ('extra','version','added'):
            with self.subTest(mutation=mutation):
                if mutation == 'extra':
                    self.mac.write(extra, 'unknown')
                else:
                    key = 'CFBundleVersion' if mutation=='version' else 'LSEnvironment'
                    info.write_bytes(plistlib.dumps(dict(host.bundle, **{key:'unknown'})))
                before = snapshot(host.app)
                row, = self.post('local/list')['hosts']
                self.assertFalse(row['ready'])
                self.assertIn('应用包',row['installHint'])
                for remove in (True,False):
                    self.post('maintenance/preview',dict(body,remove=remove),expected=409)
                self.post('local/preview',dict(name=host.name,resume=True),expected=422)
                self.assertEqual(snapshot(host.app),before)
                extra.unlink(missing_ok=True)
                info.write_bytes(raw)
        receipt.unlink()
        ticket = self.post('maintenance/preview',body)['ticket']
        self.mac.write(extra, 'unknown')
        self.post('maintenance/apply',dict(ticket=ticket,confirmed=True),expected=409)
        self.assertFalse(receipt.exists())
        self.assertEqual(extra.read_text(),'unknown')

    def test_registration_rechecks_after_each_step(self):
        host = self.deploy('register')
        receipt, _ = local.install.app_receipt(host.app,host.state)
        receipt.unlink()
        body = dict(kind='host',name=host.name,remove=False)
        run = subprocess.run
        for trigger in ('lsregister','open'):
            extra = host.app / 'keep'
            calls = []
            def drift(args, **kwargs):
                name = Path(args[0]).name
                if name in ('lsregister','open'):
                    calls.append(name)
                    if name==trigger:
                        self.mac.write(extra, 'unknown')
                    return subprocess.CompletedProcess(args,0)
                return run(args, **kwargs)
            ticket = self.post('maintenance/preview',body)['ticket']
            with patch.object(subprocess,'run',side_effect=drift):
                self.post('maintenance/apply',dict(ticket=ticket,confirmed=True),expected=409)
            self.assertEqual(calls, ['lsregister'] if trigger=='lsregister' else ['lsregister','open'])
            self.assertFalse(receipt.exists())
            self.post('maintenance/preview',body,expected=409)
            extra.unlink()

    def test_application_script_and_no_previous_owner(self):
        host = self.deploy('studio')
        # Compile just a script, without creating an app that LaunchServices could register.
        subprocess.run(['/usr/bin/osacompile', '-o', str(self.mac.tmp / 'link.scpt'),
                        '-e', envs.handler_script(host)], check=True, capture_output=True, timeout=10)
        with patch.object(links, 'unregister', side_effect=lambda *_: setattr(self.handler, 'return_value', ())) as remove:
            for restore in (False, True):
                ticket = self.post('local/link-preview', {'name':'studio', 'restore':restore})['ticket']
                self.post('local/link', {'ticket':ticket,'confirmed':True})
            remove.assert_called_once_with(host.handler, local.install.LSREGISTER)
            self.assertFalse(self.handler.return_value)

    def test_link_confirmation_drift_and_restore(self):
        self.original()
        host = self.deploy('blue')
        before = self.handler.return_value
        action = {'name':'blue', 'restore':False}
        preview = self.post('local/link-preview', action)
        self.post('local/link', {'ticket':preview['ticket'],'confirmed':False}, expected=409)
        self.app.assert_not_called()
        self.handler.return_value = ('/example/Elsewhere.app', 'org.elsewhere')
        self.post('local/link', {'ticket':preview['ticket'],'confirmed':True}, expected=422)
        self.app.assert_not_called()
        self.handler.return_value = before
        for restore, target in ((False, envs.link_target(host)), (True, before)):
            if restore:
                (self.mac.bin / 'claude').write_text('2.1.341')
                row = next(h for h in self.post('local/list')['hosts'] if h['name'] == 'blue')
                self.assertFalse(row['ready'] or row['checks']['cli'])
                self.assertTrue(row['default'] and row['restore'])
                self.post('terminal', dict(kind='host', name='blue', confirmed=True), expected=409)
            preview = self.post('local/link-preview', {**action, 'restore':restore})
            payload = {'ticket':preview['ticket'], 'confirmed':True}
            self.assertTrue(self.post('local/link', payload)['verified'])
            self.assertEqual(self.handler.return_value, target)
            self.post('local/link', payload, expected=409)
        self.post('local/link-preview', action, expected=422)
        removal = self.post('maintenance/preview', dict(kind='host', name='blue', remove=True))
        self.assertIn('移除 claude-blue', removal['changes'])

    @unittest.skipUnless(MIHOMO, 'optional offline Mihomo check')
    def test_candidate_with_real_mihomo(self):
        tools = local.install.installed_tools(self.mac.home)
        with patch.object(local.install, 'installed_tools', return_value={**tools, 'mihomo': MIHOMO}):
            self.assertEqual(self.post('local/preview', self.request_for('check'))['action'], 'listener')

    def test_registered_and_runtime_guards(self):
        host = self.deploy('guard')
        profile, _, app, port, _, _ = host.data()
        tools = local.install.installed_tools(self.mac.home)
        settings = {'name':host.name, 'config':str(host.config), 'tools':tools}
        self.network['ipv6'] = True
        self.effective()
        with self.assertRaises(runtime.SetupError):
            runtime.isolated_main(settings, ['status','--no-network'])
        with self.assertRaises(runtime.SetupError):
            runtime.isolated_main(settings, ['chrome','open'])
        self.network['ipv6'] = False
        self.effective()
        self.mac.write(profile / 'Default/Preferences', '{"other":"preserve"}')
        with patch.object(runtime, 'chrome_running', return_value='different'):
            with self.assertRaises(runtime.SetupError):
                runtime.isolated_main(settings, ['chrome','open'])
        self.assertFalse(runtime.webrtc(profile))
        with patch.object(runtime, 'chrome_running', return_value='stopped'):
            runtime.isolated_main(settings, ['chrome','open'])
        self.assertTrue(runtime.webrtc(profile))
        self.assertEqual(json.loads((profile / 'Default/Preferences').read_bytes())['other'], 'preserve')
        command = self.mac.calls()[-1][1]
        self.assertIn('--user-data-dir=' + str(profile), command)
        self.assertIn('--proxy-server=' + runtime.proxy_url(port), command)
        self.assertIn(runtime.LANGUAGES, command)
        self.assertIn('--force-webrtc-ip-handling-policy=' + runtime.WEBRTC, command)
        receipt, _ = local.install.app_receipt(app, host.state)
        receipt.unlink()
        self.assertFalse(self.post('local/list')['hosts'][0]['ready'])
        self.post('local/link-preview', {'name':'guard','restore':False}, expected=422)
        self.mac.write(host.entry, host.entry.read_text() + 'exit 1\n', 0o700)
        self.assertNotIn('launcher', self.post('local/list')['hosts'][0])
        self.post('local/preview', {'name':'guard','resume':True}, expected=422)

    def test_complete_public_policy_and_precedence(self):
        rules = self.post('local/policy')['rules']
        self.assertEqual(rules, runtime.required_rules())
        domains = rules[:13]
        networks = rules[13:]
        self.assertEqual([r.split(',')[0] for r in domains], ['DOMAIN-SUFFIX'] * 7 + ['DOMAIN'] * 6)
        self.assertEqual(networks, [
            'IP-CIDR,160.79.104.0/21,REJECT,no-resolve',
            'IP-CIDR,153.61.224.0/22,REJECT,no-resolve',
            'IP-CIDR6,2607:6bc0::/32,REJECT,no-resolve',
        ])
        self.assertTrue(runtime.protected_rules([r.replace(',no-resolve', '') for r in rules]))
        self.assertFalse(runtime.protected_rules(domains))
        for index in range(len(rules)):
            self.assertFalse(runtime.protected_rules(rules[:index] + rules[index + 1:]))
        for rule in networks:
            kind, value, _, option = rule.split(',')
            net = ipaddress.ip_network(value)
            self.assertTrue(net.is_global)
            self.assertEqual(option, 'no-resolve')
            for overlap in (net.supernet(), net, next(net.subnets())):
                for suffix in ('', ',no-resolve'):
                    before = f'{kind},{overlap},DIRECT' + suffix
                    self.assertFalse(runtime.protected_rules(domains + [before] + networks))
                    self.assertTrue(runtime.protected_rules(rules + [before]))
            for suffix in (',src', ',no-resolve,src', ',no-resolve,no-resolve', ',other'):
                self.assertFalse(runtime.protected_rules([f'{kind},{value},REJECT{suffix}'] + rules))
        for bad in ('IP-CIDR,invalid,DIRECT,no-resolve', 'IP-CIDR6,192.0.2.0/24,DIRECT,no-resolve',
                    'IP-CIDR,192.0.2.0/24,DIRECT', 'IP-CIDR,192.0.2.0/24,DIRECT,src'):
            self.assertFalse(runtime.protected_rules([bad] + rules))
        for good in ('IP-CIDR,192.0.2.0/24,DIRECT,no-resolve', 'IP-CIDR6,2001:db8::/32,DIRECT,no-resolve',
                     'DOMAIN,unrelated.example,DIRECT', 'GEOSITE,google,DIRECT'):
            self.assertTrue(runtime.protected_rules([good] + rules))

    def test_missing_network_denies_deploy_check_and_launch(self):
        host = self.deploy('protect')
        tools = local.install.installed_tools(self.mac.home)
        settings = {'name':host.name, 'config':str(host.config), 'tools':tools}
        self.network['rules'] = runtime.required_rules()[:13]
        self.effective()
        runtime.check_proxy.reset_mock()
        self.post('local/preview', {'name':host.name, 'resume':True}, expected=422)
        row = self.post('local/verify', {'name':host.name})
        self.assertFalse(row['checks']['reject'])
        self.assertIsNone(row['online'])
        for args in (['status','--no-network'], ['cc'], ['chrome','open']):
            with self.assertRaises(runtime.SetupError):
                runtime.isolated_main(settings, args)
        runtime.check_proxy.assert_not_called()

    def test_policy_and_browser(self):
        self.assertTrue(runtime.protected_rules(runtime.required_rules()))
        for before in ('MATCH,DIRECT','DOMAIN-SUFFIX,com,DIRECT','RULE-SET,unknown,DIRECT','DOMAIN-KEYWORD,api,DIRECT'):
            self.assertFalse(runtime.protected_rules([before] + runtime.required_rules()))
        self.assertFalse(runtime.protected_rules(runtime.required_rules()[1:]))
        profile = self.mac.home / 'profile'
        self.mac.write(profile / 'Default/Preferences', '{"other":42}')
        self.assertFalse(runtime.webrtc(profile))
        runtime.webrtc(profile, seed=True)
        self.assertEqual(json.loads((profile / 'Default/Preferences').read_text())['other'], 42)
        with patch.object(runtime, 'user_processes', return_value=[]), \
                patch.object(runtime, 'chrome_processes', return_value=[(1, [])]):
            self.assertEqual(runtime.chrome_running('ps', profile, 9999), 'different')

    def test_offline_installation_status_and_locations(self):
        host = self.deploy('work')
        self.original()
        profile, account = runtime.isolated_paths(self.mac.home, 'work')[:2]
        private = 'private-fixture-content'
        self.mac.write(account / 'private', private)
        self.mac.write(profile / 'private', private)
        row = next(h for h in self.post('local/list')['hosts'] if h['name']=='work')
        before = snapshot(self.mac.home)
        with patch('vmsetup.release.latest') as remote, patch.object(local.deps, 'fetch') as download, \
                patch.object(envs.Host, 'data', side_effect=AssertionError), \
                patch.object(envs.Host, 'ownership', side_effect=AssertionError):
            data = self.post('maintenance/files', {'name':'work'})
            alias = self.mac.root / 'alias'
            alias.symlink_to(self.mac.home, target_is_directory=True)
            with patch.dict(os.environ, HOME=str(alias)):
                self.assertEqual(data, self.post('maintenance/files', {'name':'work'}))
            self.post('maintenance/files', {'name':'ny'}, expected=409)
            self.post('maintenance/files', {'name':'work','path':'/tmp'}, expected=400)
            remote.assert_not_called()
            download.assert_not_called()
        self.assertEqual(snapshot(self.mac.home), before)
        self.assertIsNone(data['version'])
        self.assertIn('2.1.332',row['cliSource'])
        self.assertIn('当前',row['entryVersion'])
        paths = {r['path']:r['state'] for r in data['files']}
        self.assertIn('已存在', paths['~/' + str(host.config.relative_to(self.mac.home))])
        self.assertIn('未发现', paths['~/DevTools/workspaces/claude-work'])
        for part in ('network-backups','clash-backups','web/installers','/backups','/releases','/.removed-'):
            self.assertIn(part,str(paths))
        for value in (private, str(self.mac.home), str(self.mac.bin), '203.0.113.8', '示例出口'):
            self.assertNotIn(value, str(data))

    def test_cli_and_entry_repair_are_independent(self):
        host = self.deploy('work')
        cli = self.mac.bin / 'claude'
        good = cli.read_text()
        cli.unlink()
        body = dict(kind='host',name='work',remove=False)
        with patch.object(local.deps,'fetch') as download:
            row, = self.post('local/list')['hosts']
            self.assertFalse(row['checks']['cli'] or row['ready'])
            self.assertIn('2.1.332',row['installHint'])
            self.assertIn('继续部署',self.post('maintenance/preview',body,expected=409)['error'])
            plan = self.post('local/preview',dict(dependencies=True))
            self.assertEqual(plan['package'],local.deps.CLI)
            self.post('local/run',dict(ticket=plan['ticket'],maintenance=False),expected=409)
            download.assert_not_called()
            for override in (True, False):
                with patch.dict(os.environ, CLAUDE_BIN='/missing' if override else ''):
                    if not override:
                        self.mac.write(local.deps.cli_destination(),'foreign',0o700)
                    error = self.post('local/preview',dict(dependencies=True),expected=422)['error']
                    self.assertIn('CLAUDE_BIN' if override else '占用', error)
                    self.assertEqual(self.post('local/list')['hosts'][0]['installHint'],error)
            download.assert_not_called()
        self.mac.write(local.deps.cli_destination(),good,0o700)
        row, = self.post('local/list')['hosts']
        self.assertTrue(row['checks']['cli'])
        self.assertFalse(row['checks']['entry'] or row['ready'])
        self.assertIn('离线',row['installHint'])
        self.assertIn('离线',self.post('terminal', dict(kind='host',name='work',confirmed=True),expected=409)['error'])
        info = self.post('maintenance/files',dict(name='work'))
        self.assertIn('~/DevTools/cli/claude-code/2.1.332/bin/claude', str(info))
        with patch.object(local.runtime,'check_proxy') as probe, patch.object(local.deps,'fetch') as download:
            preview = self.post('maintenance/preview',body)
            self.assertTrue(preview['preserve'])
            self.post('maintenance/apply',dict(ticket=preview['ticket'],confirmed=True))
            probe.assert_not_called()
            download.assert_not_called()
        self.assertTrue(self.post('local/list')['hosts'][0]['ready'])
        host.launcher.chmod(0o722)
        self.assertFalse(self.post('local/list')['hosts'][0]['ready'])
        repair = self.post('maintenance/preview', body)
        self.post('maintenance/apply',dict(ticket=repair['ticket'],confirmed=True))
        self.assertEqual(host.launcher.stat().st_mode & 0o777,0o700)
        (self.mac.chrome / 'Contents/MacOS/Google Chrome').unlink()
        row, = self.post('local/list')['hosts']
        self.assertTrue(row['checks']['cli'])
        self.assertIn('Google Chrome',row['installHint'])
        self.assertFalse(row['ready'])

    def test_unregister_failure_preserves_data_and_allows_offline_repair(self):
        host = self.deploy('work')
        before = [p.read_bytes() for p in (host.entry,host.launcher,host.config,host.owner)]
        body = dict(kind='host',name='work',remove=True)
        ticket = self.post('maintenance/preview',body)['ticket']
        with patch.dict(os.environ,UNREGISTER_FAIL='1'):
            self.post('maintenance/apply',dict(ticket=ticket,confirmed=True),expected=409)
        self.assertEqual([p.read_bytes() for p in (host.entry,host.launcher,host.config,host.owner)],before)
        self.assertTrue(host.app.exists())
        self.assertFalse(host.registered())
        self.assertEqual([args for tool,args,*_ in self.mac.calls() if tool=='lsregister' and args[0]=='-u'],
                         [['-u',str(host.app)]])
        plan = self.post('maintenance/preview',dict(body,remove=False))
        self.assertIn('重新登记 Chrome 入口',plan['changes'])
        self.post('maintenance/apply',dict(ticket=plan['ticket'],confirmed=True))
        self.assertTrue(host.registered())

    def test_remove_rechecks_app_after_unregister(self):
        host = self.deploy('work')
        body = dict(kind='host', name='work', remove=True)
        ticket = self.post('maintenance/preview',body)['ticket']
        private = host.app / 'keep'
        run = subprocess.run

        def drift(args, **kwargs):
            if args[1:] == ['-u',str(host.app)]:
                self.mac.write(private, 'private')
                return subprocess.CompletedProcess(args, 0)
            return run(args, **kwargs)

        with patch.object(subprocess, 'run', side_effect=drift):
            self.post('maintenance/apply',dict(ticket=ticket,confirmed=True),expected=409)
        self.assertEqual(private.read_text(), 'private')
        self.assertTrue(host.entry.exists())
        self.post('maintenance/preview',dict(body,remove=False),expected=409)
        self.assertFalse(local.install.app_receipt(host.app,host.state)[0].exists())

    def test_remove_checks_registered_app_and_retains_host_assets(self):
        host = self.deploy('work')
        body = dict(kind='host',name='work',remove=True)
        self.handler.return_value = envs.link_target(host)
        self.post('maintenance/preview',body,expected=409)
        self.handler.return_value = ()
        ticket = self.post('maintenance/preview',body)['ticket']
        receipt,_ = local.install.app_receipt(host.app,host.state)
        receipt.touch()
        self.post('maintenance/apply',dict(ticket=ticket,confirmed=True),expected=409)
        self.assertFalse([args for t,args,*_ in self.mac.calls() if t=='lsregister' and args[0]=='-u'])
        paths = [host.config,host.owner,self.mac.effective]
        for folder in ('network-backups','clash-backups','web/installers','backups'):
            path = self.mac.state / folder / 'keep'
            self.mac.write(path,'private')
            paths.append(path)
        before = [p.read_bytes() for p in paths]
        plan = self.post('maintenance/preview', body)
        self.assertIn('端口',str(plan['preserve']))
        self.post('maintenance/apply',dict(ticket=plan['ticket'],confirmed=True))
        self.assertFalse(host.app.exists())
        self.assertTrue(self.post('local/list')['hosts'][0]['retired'])
        self.assertIn(host.data()[3],hosts.host_ports(self.mac.home))
        self.assertEqual([args for t,args,*_ in self.mac.calls() if t=='lsregister' and args[0]=='-u'],
                         [['-u',str(host.app)]])
        repair = self.post('maintenance/preview',dict(body,remove=False))
        self.post('maintenance/apply',dict(ticket=repair['ticket'],confirmed=True))
        self.assertTrue(host.registered())
        self.assertEqual([p.read_bytes() for p in paths],before)
