"""Exercise the authenticated web flow with real offline plans and a local Clash fixture."""

from contextlib import contextmanager
from hashlib import sha256
import http.client
from http.server import BaseHTTPRequestHandler
import json
import os
from pathlib import Path
import re
import secrets
import socket
import socketserver
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from vmsetup import ActionRequired, engine, guest, web
from vmsetup.network_catalog import CLASH_DIR, catalog_sources


NODE = '集成测试首跳'
TARGET = '203.0.113.17'
TARGET_PORT = 1443
EGRESS = '198.51.100.92'
ENV = 'integration-fixture'
PROXY = {'name': NODE, 'type': 'http', 'server': '192.0.2.25', 'port': 1444}
PREPARE_BOUNDARY = '测试已到达客机准备边界。'


def catalog_protocol_cases():
    ss = dict(PROXY, type='ss', cipher='aes-128-gcm', password='fixture', plugin='obfs')
    vmess = dict(PROXY, type='vmess', cipher='auto', uuid='a987fbc9-4bed-3078-cf07-9141ba07c9f3')
    return [
        (dict(ss, name='obfs no options'), False, False),
        (dict(ss, name='obfs no mode', **{'plugin-opts': {}}), False, False),
        (dict(ss, name='obfs invalid mode', **{'plugin-opts': {'mode': 'websocket'}}), False, False),
        (dict(ss, name='obfs malformed mode', **{'plugin-opts': {'mode': []}}), False, False),
        (dict(ss, name='obfs HTTP', **{'plugin-opts': {'mode': 'http'}}), True, True),
        (dict(ss, name='obfs TLS', **{'plugin-opts': {'mode': 'tls'}}), True, True),
        (dict(vmess, name='VMess number', alterId=0), True, True),
        (dict(vmess, name='VMess string zero', alterId='0'), True, True),
        (dict(vmess, name='VMess decimal ten', alterId='10'), True, True),
        (dict(vmess, name='VMess equivalent padded zero', alterId='000'), True, True),
        (dict(vmess, name='VMess invalid decimal', alterId='0.5'), False, False),
        (dict(vmess, name='VMess invalid boolean', alterId=True), False, False),
        (dict(vmess, name='VMess non-decimal notation', alterId='0x10'), False, True),
        (dict(vmess, name='VMess ambiguous leading zero', alterId='010'), False, True),
        (dict(vmess, name='VMess non-integer value', alterId=0.5), False, True),
    ]


@contextmanager
def serving(server):
    with server:
        thread = threading.Thread(target=server.serve_forever, kwargs={'poll_interval': 0.01}, daemon=True)
        thread.start()
        try:
            yield server
        finally:
            server.shutdown()
            thread.join(timeout=3)


class ClashFixture:
    def __init__(self):
        self.proved = False
        self.attempts = []
        self.endpoints = []

    @contextmanager
    def servers(self, control_path):
        fixture = self

        class ProxyHandler(socketserver.StreamRequestHandler):
            def handle(self):
                self.request.settimeout(3)
                request = self.rfile.readline(4096)
                while self.rfile.readline(4096) not in (b'\r\n', b''):
                    pass
                fixture.attempts.append((self.client_address[1], request))
                self.request.sendall(b'HTTP/1.1 200 Connection established\r\n\r\n')
                self.rfile.read(1)

        class Controller(BaseHTTPRequestHandler):
            def do_GET(self):
                fixture.endpoints.append(self.path)
                records = {
                    '/configs': {'mode': 'rule', 'mixed-port': port},
                    '/rules': {'rules': [{'type': 'IPCIDR', 'payload': f'{TARGET}/32', 'proxy': NODE}]},
                    '/proxies': {'proxies': {NODE: {'type': 'Http'}}},
                }
                if self.path == '/connections':
                    source, _ = fixture.attempts[-1]
                    records[self.path] = {'connections': [{
                        'metadata': {'sourceIP': '127.0.0.1', 'sourcePort': str(source),
                                     'inboundIP': '127.0.0.1', 'inboundPort': str(port),
                                     'destinationIP': TARGET, 'destinationPort': str(TARGET_PORT),
                                     'network': 'tcp', 'type': 'HTTPS'},
                        'rule': 'IPCIDR', 'rulePayload': f'{TARGET}/32',
                        'chains': [NODE if fixture.proved else 'DIRECT'],
                    }]}
                data = json.dumps(records[self.path]).encode()
                self.send_response(200)
                self.send_header('Content-Length', str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def log_message(self, *_args):
                pass

        with serving(socketserver.TCPServer(('127.0.0.1', 0), ProxyHandler)) as relay:
            port = relay.server_address[1]
            with serving(socketserver.UnixStreamServer(str(control_path), Controller)):
                yield port


def http_call(server, method, path, *, body=None, headers=None):
    conn = http.client.HTTPConnection('127.0.0.1', server.server_port, timeout=4)
    try:
        conn.request(method, path, body=body, headers=headers or {})
        result = conn.getresponse()
        return result.status, result.read()
    finally:
        conn.close()


class VMFlowTest(unittest.TestCase):
    def post(self, server, headers, api, data=None, *, expected=200):
        status, body = http_call(server, 'POST', f'/api/{api}', body=json.dumps(data or {}).encode(), headers=headers)
        self.assertEqual(status, expected, body)
        return json.loads(body)

    def session_headers(self, server):
        status, html = http_call(server, 'GET', '/')
        self.assertEqual(status, 200)
        nonce = re.search(rb'name="control-token" content="([\w-]+)"', html)
        self.assertIsNotNone(nonce)
        launch = parse_qs(urlsplit(server.launch_url).fragment)
        return {'Origin': server.origin, 'Content-Type': 'application/json',
                'X-Panel-Nonce': nonce[1].decode(), 'X-Panel-Write-Token': launch['write'][0]}

    def install_fixture(self, clash, control, port):
        rules = [f'IP-CIDR,{TARGET}/32,{NODE},no-resolve', 'MATCH,DIRECT']
        (clash / 'profiles').mkdir(parents=True)
        (clash / 'profiles.yaml').write_text(
            'current: fixture\nitems:\n- {uid: fixture, type: local, file: fixture.yaml}\n')
        (clash / 'profiles/fixture.yaml').write_text(json.dumps({'proxies': [PROXY], 'rules': rules}))
        (clash / 'config.yaml').write_text(json.dumps({'mixed-port': port, 'mode': 'rule'}))
        (clash / 'clash-verge.yaml').write_text(
            json.dumps({'external-controller-unix': str(control), 'proxies': [PROXY]}))

    def confirm(self, server, headers, preview):
        response = self.post(server, headers, 'run',
                             {'ticket': preview['ticket'], 'maintenance': preview['requires_maintenance']}, expected=202)
        self.assertEqual(response, {'env': ENV})
        server.thread.join(timeout=8)
        self.assertFalse(server.thread.is_alive(), '部署任务未在隔离时限内完成')
        return self.post(server, headers, 'status', {'env': ENV})

    def test_catalog_protocol_edges_in_shared_reader_and_web(self):
        cases = catalog_protocol_cases()
        checks = [(row['name'], [row], [row['name']] if usable else []) for row, usable, _ in cases]
        checks.append(('mixed subscription', [row for row, _, _ in cases],
                       [row['name'] for row, usable, _ in cases if usable]))
        with tempfile.TemporaryDirectory(prefix='avm-catalog-', dir='/tmp') as directory:
            home = Path(directory).resolve()
            source = home / 'subscription.yaml'
            env = {'HOME': str(home), 'PATH': '/usr/bin:/bin', 'LANG': 'en_US.UTF-8'}
            with patch.dict(os.environ, env), serving(web.Server(engine)) as server:
                headers = self.session_headers(server)
                for label, proxies, expected in checks:
                    source.write_text(json.dumps({'proxies': proxies}))
                    with self.subTest(case=label, entry='shared catalog'):
                        if expected:
                            self.assertEqual([list(item[2]) for item in catalog_sources(source)], [expected])
                        else:
                            with self.assertRaisesRegex(ActionRequired, '重新检测'):
                                catalog_sources(source)
                    with self.subTest(case=label, entry='web'):
                        reply = self.post(server, headers, 'catalog', {'subscription_file': str(source)},
                                          expected=200 if expected else 422)
                        if expected:
                            self.assertEqual([item['nodes'] for item in reply['subscriptions']], [expected])
                        else:
                            self.assertIn('重新检测', reply['error'])
                        self.assertEqual(set(home.iterdir()), {source})

    @unittest.skipUnless(os.environ.get('ASVM_TEST_MIHOMO'), 'optional isolated Mihomo binary')
    def test_catalog_protocol_edges_against_real_mihomo(self):
        from native import network_setup as clash

        core = Path(os.environ['ASVM_TEST_MIHOMO']).resolve()
        with tempfile.TemporaryDirectory(prefix='avm-core-', dir='/tmp') as directory:
            root = Path(directory).resolve()
            stage = root / 'stage'
            stage.mkdir()
            config = stage / 'candidate.yaml'
            cases = catalog_protocol_cases()
            checks = [(row['name'], [row], accepted) for row, _, accepted in cases]
            checks.append(('mixed subscription', [row for row, _, _ in cases], False))
            checks.append(('filtered subscription', [row for row, usable, _ in cases if usable], True))
            for label, proxies, accepted in checks:
                config.write_text(json.dumps({'proxies': proxies}))
                with self.subTest(case=label):
                    if accepted:
                        clash.offline_validate(root / 'empty', stage, [], core)
                    else:
                        with self.assertRaises(clash.SetupError):
                            clash.offline_validate(root / 'empty', stage, [], core)

    def test_two_vps_with_empty_local_profile(self):
        from vmsetup import network
        first = dict(type='socks5', server='8.8.4.4', port=1080, username='demo', password='first-fixture')
        body = dict(env=ENV, first_hop_import=json.dumps(first), mounts=[],
                    landing=dict(type='socks5', server='1.1.1.1', port=443, username='demo', password='last-fixture'))
        with tempfile.TemporaryDirectory(prefix='avm-pair-', dir='/tmp') as directory:
            home = Path(directory).resolve()
            clash = home / CLASH_DIR
            self.install_fixture(clash, home / 'control.sock', 7890)
            base = clash / 'profiles/fixture.yaml'
            base.write_text('rules: ["MATCH,DIRECT"]\n')
            with patch.dict(os.environ, {'HOME': str(home), 'ASVM_APPLICATIONS_DIR': str(home / 'apps')}), \
                    patch.object(guest, 'ROOT', home / 'repo'), patch.object(guest, 'offline_landing'), \
                    patch.object(guest, 'prepare', side_effect=ActionRequired(PREPARE_BOUNDARY)) as prepare, \
                    patch.object(network.clash, 'require_verge_closed'), patch.object(network.clash, 'offline_validate'), \
                    patch.object(network, 'verify_connection') as verify, \
                    patch.object(web.egress, 'fetch', return_value=dict(ip='8.8.8.8', timezone='Europe/Paris')) as fetch, \
                    serving(web.Server(engine)) as server:
                headers = self.session_headers(server)
                for extra in ({'node':'foo'}, {'subscription':'foo'}, {'subscription_file':'/tmp/unused'}, {'first_hop':first}):
                    self.post(server, headers, 'measure', {**body, **extra}, expected=400)
                invalid = self.post(server, headers, 'measure', dict(body, first_hop_import=json.dumps(
                    {**first, 'dialer-proxy':'DIRECT'})), expected=400)
                self.assertIn('首跳', invalid['error'])
                fetch.assert_not_called()
                seen = self.post(server, headers, 'measure', body)
                self.assertNotIn('fixture', json.dumps(seen))
                body['seen_exit'] = {k:seen[k] for k in ('egress_ip','timezone')}
                plan = self.post(server, headers, 'prepare', body)
                self.assertIn('首跳 VPS', plan['summary'])
                self.assertNotIn('first-fixture', json.dumps(plan))
                self.assertTrue(plan['requires_maintenance'])
                self.assertEqual(self.confirm(server, headers, plan)['state'], 'action_required')
                verify.assert_not_called()
                again = self.post(server, headers, 'prepare', body)
                self.assertFalse(again['requires_maintenance'])
                status = self.confirm(server, headers, again)
                self.assertEqual(status['state'], 'action_required')
                self.assertNotIn('first-fixture', json.dumps(status))
                prepare.assert_called_once()
                self.assertEqual(verify.call_args.args[5]['server'], first['server'])
                self.assertEqual(base.read_text(), 'rules: ["MATCH,DIRECT"]\n')

    def test_web_first_hop_gate_and_recover_instance(self):
        connect = socket.create_connection

        def loopback_only(address, *args, **kwargs):
            if address[0] != '127.0.0.1':
                raise AssertionError('fixture must only connect to its local listeners')
            return connect(address, *args, **kwargs)

        fixture = ClashFixture()
        private_value = f'fixture-{secrets.token_hex(6)}'
        with tempfile.TemporaryDirectory(prefix='avm-flow-', dir='/tmp') as directory:
            home = Path(directory).resolve()
            workspace = home / 'worktree'
            control = home / 'fixture.sock'
            clash = home / CLASH_DIR
            ledger = home / 'DevTools/state/vm-setup' / ENV / 'status.json'
            unauthorized = AssertionError('the fixture must never deploy a VM or invoke host services')
            with patch.dict(os.environ, {'HOME': str(home), 'ASVM_APPLICATIONS_DIR': str(home / 'apps')}), \
                    patch.object(socket, 'create_connection', side_effect=loopback_only), \
                    patch.object(guest, 'offline_landing'), \
                    patch.object(guest, 'ROOT', workspace), \
                    patch.object(guest, 'prepare', side_effect=ActionRequired(PREPARE_BOUNDARY)) as prepare, \
                    patch.object(guest, 'create', side_effect=unauthorized) as create, \
                    patch.object(guest.assets, 'run', side_effect=unauthorized) as run_host, \
                    fixture.servers(control) as port:
                with serving(web.Server(engine)) as server:
                    headers = self.session_headers(server)
                    nonce_only = {key: value for key, value in headers.items() if key != 'X-Panel-Write-Token'}
                    self.post(server, nonce_only, 'catalog', expected=403)
                    missing = self.post(server, headers, 'catalog', expected=422)
                    self.assertIn('重新检测', missing['error'])
                    self.assertFalse(ledger.exists())

                    self.install_fixture(clash, control, port)
                    sources = self.post(server, headers, 'catalog')['subscriptions']
                    self.assertEqual([item['nodes'] for item in sources], [[NODE]])
                    landing = dict(type='socks5', server=TARGET, port=TARGET_PORT, username='fixture', password=private_value)
                    request = {'env': ENV, 'subscription': sources[0]['id'], 'node': sources[0]['nodes'][0],
                               'landing': landing, 'egress_ip': EGRESS, 'timezone': 'UTC', 'mounts': []}
                    preview = self.post(server, headers, 'preview', request)
                    self.assertFalse(preview['requires_maintenance'])
                    self.assertEqual(preview['landing_server'], TARGET)
                    self.assertIn(f'宿主首跳监听端口 {port}', preview['summary'])
                    ports = re.search(r'SSH (\d+)，Orca (\d+)，浏览器转发 (\d+)', preview['summary'])
                    self.assertIsNotNone(ports, preview['summary'])
                    self.assertEqual(len({port, *map(int, ports.groups())}), 4)
                    subscribed = clash / 'profiles/fixture.yaml'
                    valid = subscribed.read_bytes()
                    subscribed.write_text(json.dumps({'proxies': [dict(PROXY, type='ss')]}))
                    blocked = self.post(server, headers, 'catalog', expected=422)
                    self.assertIn('重新检测', blocked['error'])
                    self.post(server, headers, 'preview', request, expected=422)
                    subscribed.write_bytes(valid)

                    self.assertFalse(ledger.exists())
                    self.assertEqual(fixture.endpoints, [])
                    self.assertEqual(fixture.attempts, [])
                    failed = self.confirm(server, headers, preview)
                    self.assertEqual(failed['state'], 'action_required')
                    self.assertFalse(failed['deployed'])
                    steps = {step['id']: step for step in failed['steps']}
                    for stage in ('catalog', 'preview'):
                        self.assertEqual(steps[stage]['state'], 'complete')
                    self.assertEqual(steps['first_hop']['state'], 'action_required')
                    message = steps['first_hop']['message']
                    self.assertIn('首跳与所选节点不一致', message)
                    self.assertEqual(steps['prepare']['state'], 'pending')
                    self.assertEqual(steps['create']['state'], 'pending')
                    prepare.assert_not_called()
                    create.assert_not_called()
                    self.assertTrue(ledger.is_file())
                    self.assertNotIn(private_value, ledger.read_text())
                    self.assertNotIn(private_value, json.dumps(failed))

                with serving(web.Server(engine)) as restarted:
                    headers = self.session_headers(restarted)
                    self.assertEqual(self.post(restarted, headers, 'status', {'env': ENV}), failed)
                    retry = self.post(restarted, headers, 'preview', request)
                    self.assertEqual(self.confirm(restarted, headers, retry), failed)
                    self.assertEqual([data for _, data in fixture.attempts],
                                     [f'CONNECT {TARGET}:{TARGET_PORT} HTTP/1.1\r\n'.encode()] * 2)
                    prepare.assert_not_called()

                    fixture.proved = True
                    retry = self.post(restarted, headers, 'preview', request)
                    resumed = self.confirm(restarted, headers, retry)
                    self.assertEqual(resumed['env'], ENV)
                    steps = {step['id']: step for step in resumed['steps']}
                    self.assertEqual(steps['first_hop']['state'], 'complete')
                    self.assertEqual(steps['prepare']['message'], PREPARE_BOUNDARY)
                    self.assertEqual(steps['create']['state'], 'pending')
                    prepare.assert_called_once()
                    self.assertEqual(prepare.call_args.args[1], port)
                    bound_request = prepare.call_args.args[0]
                    binding = sha256(NODE.encode('utf-8')).hexdigest()
                    self.assertEqual(bound_request['_first_hop_sha256'], binding)
                    self.assertNotIn(binding, json.dumps(resumed))
                    planned_ports = prepare.call_args.kwargs['expected_preview']['ports']
                    self.assertEqual(set(planned_ports.values()), set(map(int, ports.groups())))

                create.assert_not_called()
                run_host.assert_not_called()
                for path in (workspace / 'envs', home / '.lima-asvm',
                             home / 'DevTools/state' / f'{ENV}-vm', home / 'Library/LaunchAgents'):
                    self.assertFalse(path.exists(), path)


if __name__ == '__main__':
    unittest.main()
