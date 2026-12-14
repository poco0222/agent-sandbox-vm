"""Isolated Mac deployment exercises. No system handlers, personal profiles or public network."""
from hashlib import sha256
import ipaddress
import json
import os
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
        self.mock(patch.object(runtime, 'check_socket'))
        self.mock(patch.object(runtime, 'check_proxy'))
        self.mock(patch.object(runtime, 'ipv6_probe', return_value='closed'))
        self.mock(patch('vmsetup.acceptance.local_route',return_value='absent'))
        self.handler = self.mock(patch.object(links, 'default_handler', return_value=()))
        self.mock(patch.object(links, 'set_handler', side_effect=lambda item: setattr(self.handler, 'return_value', item)))
        self.app = self.mock(patch.object(envs, 'install_handler'))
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
        Path(self.handler.return_value[0]).mkdir()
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
        with patch.object(runtime, 'chrome_running', return_value='different'):
            with self.assertRaises(runtime.SetupError):
                runtime.isolated_main(settings, ['chrome','open'])
        with patch.object(runtime, 'chrome_running', return_value='stopped'):
            runtime.isolated_main(settings, ['chrome','open'])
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
        self.assertEqual([r.split(',')[0] for r in rules], ['DOMAIN-SUFFIX'] * 7 + ['DOMAIN'] * 6 +
                         ['IP-CIDR', 'IP-CIDR6'])
        self.assertTrue(runtime.protected_rules([r.replace(',no-resolve', '') for r in rules]))
        self.assertFalse(runtime.protected_rules(rules[:13]))
        for index in range(len(rules)):
            self.assertFalse(runtime.protected_rules(rules[:index] + rules[index + 1:]))
        for rule in rules[-2:]:
            kind, value, _, option = rule.split(',')
            net = ipaddress.ip_network(value)
            self.assertTrue(net.is_global)
            self.assertEqual(option, 'no-resolve')
            for overlap in (net.supernet(), net, next(net.subnets())):
                for suffix in ('', ',no-resolve'):
                    before = f'{kind},{overlap},DIRECT' + suffix
                    self.assertFalse(runtime.protected_rules(rules[:-2] + [before] + rules[-2:]))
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
