"""Synthetic controller, kernel output and isolated managed entry. Never inspect the real client."""
import errno
import json
import os
from pathlib import Path
import socketserver
import stat
import subprocess
import sys
import threading
import unittest
from http.server import BaseHTTPRequestHandler
from types import SimpleNamespace
from unittest.mock import patch

from test_host_environments import HostCase
from native import runtime
from vmsetup import ActionRequired, hosts, local, network_probe, web


class HostNetworkTests(HostCase):
    def setUp(self):
        super().setUp()
        self.add_listener(42012)
        self.effective()

    def check(self):
        return runtime.check_listener(self.mac.home, 42012, '/usr/bin/ruby', '示例出口')

    def test_live_policy_prefix_and_real_rule_shapes(self):
        self.network['rules'][:0] = ['IP-CIDR,192.0.2.5/32,vm,no-resolve', 'DOMAIN,other.example.,DIRECT']
        self.effective()
        _, config, rules, proxies = self.live.return_value
        rules[1]['payload'] = 'other.example'
        rules[2]['type'] = 'DomainSuffix'
        rules[-1]['type'] = 'Match'
        identity = self.check().require()
        rules[0]['extra'] = {'disabled':False, 'hitCount':99}
        proxies['示例节点']['history'] = [42]
        rules[-1]['proxy'] = 'other'
        self.assertEqual(self.check().require(), identity)
        for index, values in ((0, dict(proxy='other')), (2, dict(extra={'disabled':True})),
                              (-2, dict(payload='2001:db8::/32')), (-3, dict(type='SrcIPCIDR'))):
            with self.subTest(index=index), patch.dict(rules[index], values):
                self.assertIs(self.check().checks['reject'], False)
        rules[1], rules[2] = rules[2], rules[1]
        self.assertFalse(self.check().checks['network'])
        self.network['rules'][0] = 'IP-CIDR,192.0.2.5/32,vm'
        self.effective()
        self.assertIs(self.check().checks['reject'], False)

    def test_live_group_and_switches(self):
        _, config, _, proxies = self.live.return_value
        self.assertIsNone(self.check().checks['dns_ipv6'])
        for bad in (dict(mode='global'), dict(tun={'enable':False}), dict(ipv6=True)):
            with patch.dict(config, bad):
                self.assertIs(self.check().checks['network'], False)
        for bad in (dict(mode=None), dict(tun={}), dict(ipv6=0)):
            with patch.dict(config, bad):
                self.assertIsNone(self.check().checks['network'])
        for name in ('DIRECT', '', '示例出口'):
            with patch.dict(proxies['示例出口'], now=name, all=[name]):
                self.assertIs(self.check().checks['group'], False)
        with patch.dict(proxies['示例节点'], type='Direct'):
            self.assertIs(self.check().checks['group'], False)
        self.network['dns'] = {'ipv6': True}
        self.effective()
        self.assertIs(self.check().checks['network'], False)

    def test_omitted_file_settings_and_live_conflicts(self):
        self.network['mode'] = 'Rule'
        del self.network['tun'], self.network['ipv6']
        self.effective()
        config = self.live.return_value[1]
        config['mode'] = 'Rule'
        self.check().require()
        for key, value, hint in [('tun', {'enable': False}, 'TUN'), ('ipv6', True, 'IPv6')]:
            with patch.dict(config, {key: value}):
                result = self.check()
                self.assertIs(result.checks[key], False)
                self.assertIn(hint, result.problem)
        for key in ('mode', 'tun', 'ipv6'):
            with patch.dict(config):
                del config[key]
                result = self.check()
                self.assertIsNone(result.checks['network'])
                self.assertIsNone(result.checks[key])
                self.assertTrue(all(result.checks[k] for k in ('mode','tun','ipv6','group','reject') if k != key))
        for key in ('port','mixed-port','socks-port','redir-port','tproxy-port'):
            with patch.dict(config, {key:42012}):
                self.assertIs(self.check().checks['listener'], False)

    def test_nested_dialer_selection_and_drift(self):
        self.network['proxies'][0]['dialer-proxy'] = 'relay'
        self.effective()
        nodes = self.live.return_value[3]
        nodes['relay'] = {'type':'Fallback', 'now':'first', 'all':['first','DIRECT'], 'dialer-proxy':''}
        nodes['first'] = {'type':'Http', 'id':'one', 'dialer-proxy':''}
        identity = self.check().require()
        nodes['first']['id'] = 'two'
        self.assertNotEqual(self.check().require(), identity)
        for name, changes in [('relay', dict(now='DIRECT')), ('relay', dict(now='')),
                              ('relay', dict(now='missing', all=['missing'])),
                              ('first', {'dialer-proxy':'示例出口'}),
                              ('示例节点', {'dialer-proxy':'first'}), ('示例节点', {'dialer-proxy':''})]:
            with patch.dict(nodes[name], changes):
                self.assertIn('代理组', self.check().problem)
        del nodes['relay']
        self.assertIn('代理组', self.check().problem)

    def test_managed_first_hop_is_part_of_identity(self):
        route = [dict(name='first', type='ss'), dict(name='exit', type='http', **{'dialer-proxy':'first'})]
        nodes = {'entry':dict(type='Selector', now='exit', all=['exit']),
                 'exit':{'type':'Http','dialer-proxy':'first'}, 'first':dict(type='Shadowsocks', id='one')}
        chain = runtime.selected_chain(nodes, 'entry', route)
        self.assertTrue(chain)
        nodes['first']['id'] = 'two'
        self.assertNotEqual(chain, runtime.selected_chain(nodes, 'entry', route))
        nodes['first']['dialer-proxy'] = 'DIRECT'
        self.assertFalse(runtime.selected_chain(nodes, 'entry', route))

    def test_fixed_route_rejects_first_hop_edits_and_missing_owner_is_unknown(self):
        first = dict(name='asvm-host-first',type='http',port=1111)
        exit_node = {'type':'http','port':2222,'dialer-proxy':first['name'],'ip-version':'ipv4'}
        group = 'asvm-host-fake-' + runtime.route_digest(runtime.node_digest(first),exit_node)
        exit_node['name'] = group+'-exit'
        self.network['proxies'] += [first,exit_node]
        self.network['proxy-groups'].append(dict(name=group,type='select',proxies=[exit_node['name']]))
        self.network['listeners'][0].update(name='fixture',proxy=group)
        self.effective()
        def fixed():
            return runtime.check_listener(self.mac.home,42012,'/usr/bin/ruby',group,observation={})
        fixed().require()
        with patch.object(self.live,'side_effect',runtime.ListenerUnknown()):
            unknown = fixed()
            self.assertIsNone(unknown.checks['network'])
            self.assertIn('无法确认专用监听归属',unknown.problem)
            with self.assertRaises(runtime.SetupError):
                unknown.require()
        first['port'] += 1
        self.effective()
        self.assertIn('固定双跳',fixed().problem)

    def test_compatible_release_still_requires_pinned_runtime_tools_and_helpers(self):
        from hashlib import sha256
        host = self.deploy('prior')
        _, script, _ = host.verify_release()
        (self.mac.repo/'native/runtime.py').write_bytes(script+b'\n')
        self.assertFalse(hosts.current_entry(host))
        with patch.object(hosts,'PRE_OBSERVATION_RUNTIME',sha256(script).hexdigest()):
            self.assertTrue(hosts.current_entry(host))
            with patch.dict(os.environ,OPEN_BIN=str(self.mac.bin/'ps')):
                self.assertFalse(hosts.current_entry(host))
            (self.mac.repo/'native/links.py').write_bytes(b'')
            self.assertFalse(hosts.current_entry(host))

    def test_failure_blocks_web_publication_and_launch_but_allows_repair(self):
        host = self.deploy('safe')
        runtime.check_proxy.reset_mock()
        self.live.side_effect = PermissionError('private-fixture')
        row = self.post('local/verify', {'name':host.name, 'confirmed':True})
        self.assertTrue(row['ready'])
        self.assertIsNone(row['checks']['network'])
        self.assertNotIn('private-fixture', json.dumps(row))
        with patch.object(web, 'open_terminal') as start, patch.object(local.clash, 'preview_network') as write:
            self.post('terminal', dict(name=host.name, kind='host', confirmed=True), expected=409)
            self.post('local/preview', dict(name=host.name, resume=True), expected=422)
            start.assert_not_called()
            write.assert_not_called()
        settings = dict(name=host.name, config=str(host.config), tools=local.install.installed_tools(self.mac.home))
        with patch.object(os, 'execve') as run:
            for args in (['status','--no-network'], ['status'], ['cc','check'], ['cc','env'], ['cc'], ['chrome','open']):
                with self.assertRaisesRegex(runtime.SetupError, '无法核实'):
                    runtime.isolated_main(settings, args)
            run.assert_not_called()
        runtime.check_proxy.assert_not_called()
        body = dict(kind='host', name=host.name, remove=False)
        host.launcher.unlink()
        ticket = self.post('maintenance/preview', body)['ticket']
        self.post('maintenance/apply', dict(ticket=ticket, confirmed=True))
        self.assertTrue(host.inspect())

    def test_published_entry_warns_and_stops_before_network(self):
        host = self.deploy('check')
        env = {**self.mac.env, 'PROXY_URL':runtime.proxy_url(host.data()[3])}
        def call(*args):
            return subprocess.run([host.entry, *args], env=env, cwd='/', capture_output=True, text=True, timeout=8)
        result = call('status','--no-network')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn(runtime.CORE_NOTICE, result.stderr)
        self.assertIn('DNS', result.stderr)
        self.live.return_value[1]['mode'] = 'direct'
        self.mac.write(self.mac.home / 'controller.json', json.dumps(self.live.return_value))
        before = len(self.mac.calls())
        for args in (('cc',), ('cc','check'), ('chrome','open'), ('cc','--handle-uri','claude-cli://open?repo=foo')):
            result = call(*args)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn('规则模式', result.stderr)
        self.assertFalse({'curl','open','claude'} & {name for name,*_ in self.mac.calls()[before:]})

    def test_changed_selection_invalidates_launch_ticket_and_publish(self):
        host = self.deploy('drift')
        def switch(*args):
            proxies = self.live.return_value[3]
            proxies['other'] = dict(type='Http')
            proxies['示例出口'].update(now='other', all=['other'])
        subject = dict(kind='host', name=host.name, phase='before')
        ticket = self.post('accept/read', subject)['ticket']
        settings = dict(name=host.name, config=str(host.config), tools=local.install.installed_tools(self.mac.home))
        with patch.object(runtime, 'check_proxy', side_effect=switch), patch.object(os, 'execve') as start:
            with self.assertRaisesRegex(runtime.SetupError, '变化'):
                runtime.isolated_main(settings, ['cc'])
            start.assert_not_called()
        self.post('accept/current', dict(subject, ticket=ticket), expected=409)
        self.effective()
        request = dict(name=host.name, resume=True)
        plan = self.post('local/preview', request)
        with patch.object(runtime, 'check_proxy', side_effect=switch), patch.object(local.envs, 'publish') as publish:
            self.assertEqual(self.run_stage(plan)['state'], 'action_required')
            publish.assert_not_called()


class OwnershipTests(unittest.TestCase):
    top = ',state,\nworker.8,,\ntcp4 *:42013<->*:*,Listen,\nCore X.42,,\n'
    listening = 'tcp4 127.0.0.1:42012<->*:*,Listen,\n'

    def test_nettop_requires_one_complete_loopback_listener_and_process(self):
        connections = ('tcp6 fe80::1%en0.42014<->fe80::2%en0.42012,SynSent,\n'
                       'tcp6 *.42015<->*.*,Listen,\n'
                       'tcp4 127.0.0.1:42012<->127.0.0.1:42011,Established,\n'
                       'tcp4 127.0.0.1:42011<->127.0.0.1:42012,CloseWait,\n')
        table = self.top + connections + self.listening
        self.assertEqual(runtime.nettop_pid(table + 'last.73,,\n' + connections, 42012), 42)
        for extra in (self.listening, 'other.77,,\n'+self.listening, 'tcp4 *:42012<->*:*,Listen,\n',
                      'tcp4 127.0.0.2:42012<->*:*,Listen,\n', 'tcp6 ::1.42012<->*.*,Listen,\n',
                      'tcp6 *.42012<->*.*,Listen,\n'):
            with self.assertRaises(runtime.ListenerConflict):
                runtime.nettop_pid(table + extra, 42012)
        for bad in ('', ',state,\n'+self.listening, self.top+connections, table[:-1], table+'\n',
                    table.replace(',state,', 'time,state,'), table.replace('Core X.42', 'unknown'),
                    table.replace('Core X.42', 'core.0'), table.replace('Core X.42', 'bad,core.8'),
                    table.replace('Core X.42', 'core.4294967338'), table.replace('*,Listen,', '*,Listen'),
                    table.replace('*,Listen,', '*,,'),
                    table+'tcp4 127.0.0.1:42012<->*:*,LISTEN,\n', table+'tcp6 ::1:42012<->*.*,Listen,\n',
                    table+'tcp4 127.0.0.1:42012<->*:*,Established,\n', table+'tcp4 broken,Listen,\n'):
            with self.assertRaises(runtime.ListenerUnknown):
                runtime.nettop_pid(bad, 42012)

    def test_nettop_only_after_successful_zero_bytes_and_keeps_core_checks(self):
        header = b'Proto Recv-Q Send-Q Local Address Foreign Address (state) rxbytes txbytes process:pid state\n'
        line = b'tcp4 0 0 127.0.0.1.42012 *.* LISTEN 0 0 core:42 0\n'
        secondary = (self.top + self.listening).encode()
        home = Path('/fixture')
        def executable(pid, buffer, size):
            self.assertEqual(pid,42)
            buffer.value=os.fsencode(runtime.SERVICE_CORE)
            return len(buffer.value)
        for outputs in ([header+line,b'0'], [b'',secondary,b'0']):
            with patch.object(subprocess,'check_output',side_effect=outputs) as read, \
                    patch.object(runtime.ctypes,'CDLL',return_value=SimpleNamespace(proc_pidpath=executable)), \
                    patch.object(runtime,'core_file',return_value=None) as check:
                self.assertEqual(runtime.listener_owner(home,42012),(42,0,runtime.SERVICE_CORE,None))
                check.assert_called_once_with(home,runtime.SERVICE_CORE,0)
                self.assertEqual(read.call_count,len(outputs))
                self.assertEqual(read.call_args_list[0].args[0],('/usr/sbin/netstat','-anv','-p','tcp'))
                if len(outputs)==3:
                    sample=read.call_args_list[1]
                    self.assertEqual(sample.args[0],('/usr/bin/nettop','-L','1','-m','tcp','-n','-J','state'))
                    self.assertLessEqual(sample.kwargs['timeout'],3)
        for failure in (b'\n',b' ',header,header+line+line,b'broken',subprocess.TimeoutExpired('netstat',3),
                        subprocess.CalledProcessError(1,'netstat'),PermissionError()):
            with patch.object(subprocess,'check_output',side_effect=[failure,secondary]) as read, \
                    self.assertRaises(runtime.NETWORK_ERRORS):
                runtime.listener_owner(home,42012)
            self.assertEqual(read.call_count,1)
        for failure in (b'',b'broken',subprocess.TimeoutExpired('nettop',3),subprocess.CalledProcessError(1,'nettop')):
            with patch.object(subprocess,'check_output',side_effect=[b'',failure]) as read, \
                    self.assertRaises(runtime.NETWORK_ERRORS):
                runtime.listener_owner(home,42012)
            self.assertEqual(read.call_count,2)

    def test_nettop_owner_bound_to_controller_and_rechecked(self):
        table = (self.top+self.listening).encode()
        def executable(pid, buffer, size):
            buffer.value=os.fsencode(runtime.SERVICE_CORE)
            return len(buffer.value)
        with patch.object(runtime.ctypes,'CDLL',return_value=SimpleNamespace(proc_pidpath=executable)), \
                patch.object(runtime,'core_file',return_value=None), patch.object(runtime,'controller_path'), \
                patch.object(runtime,'controller_socket',return_value=SimpleNamespace(st_dev=1,st_ino=2)), \
                patch.object(runtime,'api_get') as get, \
                patch.object(subprocess,'check_output',side_effect=[b'',table,b'0',b'',table,b'0',
                                                                  b'',table.replace(b'.42,',b'.43,'),b'0']):
            get.side_effect=runtime.ListenerConflict()
            with self.assertRaises(runtime.ListenerConflict):
                runtime.live_network(Path('/fixture'),42012,None,None)
            self.assertEqual(get.call_args.kwargs['pid'],42)
            get.side_effect=[{},dict(rules=[]),dict(proxies={})]
            with self.assertRaises(ValueError):
                runtime.live_network(Path('/fixture'),42012,None,None)
            self.assertTrue(all(call.kwargs['pid']==42 for call in get.call_args_list))

    def test_publish_rechecks_live_selection_and_ports_before_connect(self):
        first = dict(name='first', type='http')
        route = {'proxy-groups':dict(name='group'), 'proxies':dict(name='exit', type='http')}
        nodes = {'group':dict(type='Selector', now='exit', all=['exit']),
                 'exit':{'type':'Http', 'dialer-proxy':'first'}, 'first':dict(type='Http')}
        config = dict(mode='Rule', tun={'enable':True}, ipv6=False)
        def attempt():
            with patch.object(network_probe, 'controller_endpoint', return_value=(None, {})), \
                    patch.object(network_probe, 'api_get', side_effect=[config, {'rules':[]}, {'proxies':nodes}]), \
                    patch.object(network_probe.socket, 'create_connection', side_effect=OSError) as connect, \
                    self.assertRaises(ActionRequired):
                network_probe.verify_connection(None, 42012, None, None, ['first'], first, route=route, host_pid=42)
            return connect.called
        self.assertTrue(attempt())
        with patch.dict(config, port=42012):
            self.assertFalse(attempt())
        with patch.dict(nodes['first'], {'dialer-proxy':'DIRECT'}):
            self.assertFalse(attempt())

    def test_service_permission_exception_is_narrow(self):
        path = runtime.SERVICE_CORE
        directory = SimpleNamespace(st_uid=0, st_mode=stat.S_IFDIR | 0o700)
        for error in (errno.EPERM, errno.EACCES):
            with patch.object(Path, 'lstat', side_effect=[directory, PermissionError(error, 'denied')]):
                self.assertIsNone(runtime.core_file(Path('/home'), path, 0))
        with patch.object(Path, 'lstat', side_effect=[directory, FileNotFoundError]), self.assertRaises(OSError):
            runtime.core_file(Path('/home'), path, 0)
        for wrong, uid in ((path, 501), (Path('/tmp') / path.name, 0)):
            with self.assertRaises(runtime.ListenerConflict):
                runtime.core_file(Path('/home'), wrong, uid)
        app = Path('/Applications/Clash Verge.app/Contents/MacOS/verge-mihomo')
        with patch.object(Path, 'resolve', return_value=app), patch.object(Path, 'lstat', side_effect=PermissionError), \
                self.assertRaises(PermissionError):
            runtime.core_file(Path('/home'), app, 0)

    def test_root_core_inside_user_owned_bundle(self):
        home = Path('/home')
        directory = SimpleNamespace(st_uid=501, st_mode=stat.S_IFDIR | 0o755)
        binary = SimpleNamespace(st_uid=0, st_mode=stat.S_IFREG | 0o4755, st_nlink=1, st_dev=1, st_ino=2, st_ctime_ns=3)
        for root in (Path('/Applications'), home / 'Applications'):
            app = root / 'Clash Verge.app/Contents/MacOS/verge-mihomo'
            with patch.object(os, 'getuid', return_value=501), patch.object(Path, 'resolve', return_value=app):
                def check():
                    with patch.object(Path, 'lstat', side_effect=[directory]*3 + [binary]):
                        return runtime.core_file(home, app, 0)
                self.assertEqual(check(), (1,2,3))
                for item, values in ((directory, dict(st_uid=502)), (directory, dict(st_mode=stat.S_IFDIR | 0o775)),
                                     (directory, dict(st_mode=stat.S_IFLNK)), (binary, dict(st_uid=501)),
                                     (binary, dict(st_nlink=2))):
                    with patch.dict(vars(item), values), self.assertRaises(runtime.ListenerConflict):
                        check()

    def test_kernel_table_requires_one_unambiguous_loopback_binding(self):
        header = 'Proto Recv-Q Send-Q Local Address Foreign Address (state) rxbytes txbytes process:pid state'
        listen = 'tcp4 0 0 127.0.0.1.42012 *.* LISTEN 0 0 core:42 0'
        self.assertEqual(runtime.listener_pid([header, listen], 42012), 42)
        for rows in ([], [listen], [header,listen,listen], [header,listen.replace('core:', 'other core:')],
                     [header,listen.replace('127.0.0.1', '*')], [header,listen.replace('tcp4','tcp46')]):
            with self.assertRaises(ValueError):
                runtime.listener_pid(rows, 42012)

    @unittest.skipUnless(sys.platform == 'darwin', 'Darwin Unix peer credentials')
    def test_credential_never_sent_to_other_peer(self):
        calls = []
        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *_):
                pass
            def do_GET(self):
                calls.append(self.headers.get('Authorization'))
                self.send_response(200)
                self.end_headers()
                self.wfile.write(b'{}')
        import tempfile
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / 'control.sock'
            with socketserver.UnixStreamServer(str(path), Handler) as server:
                thread = threading.Thread(target=server.serve_forever, args=(0.01,), daemon=True)
                thread.start()
                try:
                    headers = runtime.controller_headers('synthetic')
                    with self.assertRaises(runtime.ListenerConflict):
                        runtime.api_get(path, headers, '/configs', pid=os.getpid()+1)
                    self.assertEqual(runtime.api_get(path, headers, '/configs', pid=os.getpid()), {})
                    self.assertEqual(calls, ['Bearer synthetic'])
                finally:
                    server.shutdown()
                    thread.join()
