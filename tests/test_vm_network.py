"""Run the VM subscription gate and proxy evidence checks with throwaway host state."""

from base64 import b64encode
from contextlib import contextmanager
from hashlib import md5, sha256
from http.server import BaseHTTPRequestHandler
import json
import os
from pathlib import Path
import socket
import socketserver
import stat
import subprocess
import tempfile
import threading
import time
import unittest
from unittest.mock import Mock, patch

from vmsetup import ActionRequired, egress, guest, hosts, network, network_probe
from vmsetup.network_catalog import LIMIT, concrete


LANDING_IP = '203.0.113.17'
LANDING_PORT = 1443
NODE = '测试首跳'
SUBSCRIPTION = {
    'proxies': [
        dict(name=NODE, type='http', server='192.0.2.25', port=1444, username='fixture', password='synthetic auth'),
        {'name': 'DIRECT', 'type': 'direct'},
        {'name': 'REJECT', 'type': 'reject'},
        {'name': 'Remaining', 'type': 'socks5'},
        {'name': '剩余流量 20 GB', 'type': 'http', 'server': '192.0.2.1', 'port': 80},
        {'name': 'Cascaded', 'type': 'http', 'server': '192.0.2.1', 'port': 80, 'dialer-proxy': NODE},
    ],
    'proxy-groups': [{'name': 'Global Choice', 'type': 'select', 'proxies': ['DIRECT', NODE]}],
    'rules': ['MATCH,Global Choice'],
}


class VMNetworkTest(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory(prefix='avn-', dir='/tmp')
        self.addCleanup(directory.cleanup)
        self.home = Path(directory.name).resolve()
        self.root = self.home / network.clash.CLASH_DIR
        self.start_patch(patch.dict(os.environ, {'HOME': str(self.home), 'ASVM_APPLICATIONS_DIR': str(self.home / 'none')}))
        self.start_patch(patch.object(guest, 'profiles', return_value=self.home / 'envs'))
        self.start_patch(patch.object(hosts, 'legacy_reservations', return_value=[]))
        self.write('profiles.yaml', 'current: fixture\nitems:\n- {uid: fixture, type: remote, file: fixture.yaml}\n')
        self.fixture()
        self.request = {'env': 'review', 'subscription': network.catalog()[0]['id'], 'node': NODE,
                        'landing': {'type': 'http', 'server': LANDING_IP, 'port': LANDING_PORT, 'username': 'fixture', 'password': 'landing secret'},
                        'egress_ip': '198.51.100.92'}

    def start_patch(self, patcher):
        result = patcher.start()
        self.addCleanup(patcher.stop)
        return result

    def write(self, relative, value):
        path = self.root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(value if isinstance(value, str) else json.dumps(value, ensure_ascii=False))
        return path

    def fixture(self, **changes):
        # Candidates given to the real core in the integration test contain only valid proxies.
        self.write('profiles/fixture.yaml', {**SUBSCRIPTION, **changes})

    def snapshot(self):
        return {path.relative_to(self.root): path.read_bytes() for path in self.root.rglob('*.yaml')}

    def test_catalog_reads_cached_nodes_only_and_keeps_source_secrets_private(self):
        url = 'https://example.test/file?token=synthetic-subscription-token'
        default = md5(url.encode(), usedforsecurity=False).hexdigest()
        self.fixture(**{'proxy-providers': {'remote': {'type': 'http', 'url': url},
                                            'nested': {'type': 'file', 'path': './nested/provider.yaml', 'filter': '^Kept'},
                                            'missing': {'type': 'http', 'url': 'https://example.test/uncached'}}})
        self.write(f'proxies/{default}', {'proxies': [
            dict(name='Provider', type='ss', server='192.0.2.10', port=443, cipher='aes-128-gcm', password='sample')]})
        self.write('nested/provider.yaml', {'proxies': [
            dict(name=name, type='ss', server='192.0.2.10', port=443,
                 cipher='aes-128-gcm', password='sample') for name in ('Kept', 'Filtered')]})
        subscription = self.home / 'external.yaml'
        subscription.write_text('proxies:\n- {name: Local, type: socks5, server: 192.0.2.10, port: 1080}\n')
        sources = network.catalog(subscription)
        self.assertEqual([source['nodes'] for source in sources], [[NODE, 'Provider', 'Kept'], ['Local']])
        self.assertNotIn('token', json.dumps(sources))
        self.assertNotIn(str(subscription), json.dumps(sources))

    def test_remote_link_and_pseudo_proxies_do_not_pass_subscription_gate(self):
        self.fixture(proxies=SUBSCRIPTION['proxies'][1:], **{'proxy-providers': {
            'remote': {'type': 'http', 'url': 'https://example.test/?token=private'}}})
        with self.assertRaisesRegex(ActionRequired, '重新检测'):
            network.catalog()

    def test_missing_auth_nodes_do_not_pass_catalog(self):
        malformed = {'name': 'Incomplete SS', 'type': 'ss', 'server': '192.0.2.10', 'port': 443}
        self.fixture(proxies=[malformed])
        with self.assertRaisesRegex(ActionRequired, '重新检测'):
            network.catalog()
        self.fixture(proxies=[malformed, SUBSCRIPTION['proxies'][0]])
        self.assertEqual(network.catalog()[0]['nodes'], [NODE])

    def test_supported_protocols_require_complete_auth_and_connection_fields(self):
        shared = dict(name='Fixture', server='192.0.2.10', port=443)
        wg_key = b64encode(b'F' * 32).decode()
        fixtures = [
            ('ss', dict(cipher='aes-128-gcm', password='test'), ('cipher', 'password')),
            ('ssr', dict(cipher='chacha20-ietf', password='test', obfs='plain', protocol='origin'),
             ('password', 'protocol', 'obfs')),
            ('vmess', dict(uuid='fixture-id', alterId=0, cipher='auto'), ('uuid', 'alterId', 'cipher')),
            ('vless', dict(uuid='fixture-id'), ('uuid',)),
            ('trojan', dict(password='test'), ('password',)),
            ('hysteria', dict(up='10 Mbps', down='20 Mbps'), ('up', 'down')),
            ('hysteria2', dict(password='test'), ('password',)),
            ('tuic', dict(token='test'), ('token',)),
            ('tuic', dict(uuid='a987fbc9-4bed-3078-cf07-9141ba07c9f3', password='test'), ('uuid', 'password')),
            ('socks5', dict(username='tester', password='test'), ('username', 'password')),
            ('http', dict(username='tester', password='test'), ('username', 'password')),
            ('snell', dict(psk='test'), ('psk',)),
            ('ssh', dict(username='tester', password='test'), ('username', 'password')),
            ('mieru', dict(transport='TCP', username='tester', password='test'), ('transport', 'username', 'password')),
            ('anytls', dict(password='test'), ('password',)),
            ('wireguard', dict(ip='10.0.0.2') | {'private-key': wg_key, 'public-key': wg_key},
             ('ip', 'private-key', 'public-key')),
        ]
        for kind, fields, required in fixtures:
            row = dict(shared, type=kind, **fields)
            with self.subTest(protocol=kind):
                self.assertTrue(concrete(row))
            for missing in required:
                with self.subTest(protocol=kind, missing=missing):
                    self.assertFalse(concrete({key: value for key, value in row.items() if key != missing}))
        for kind in ('http', 'socks5'):
            self.assertTrue(concrete(dict(shared, type=kind)))
        self.assertTrue(concrete(dict(shared, type='ss', cipher='none', password='')))
        self.assertFalse(concrete(dict(shared, type='ss', cipher='2022-blake3-aes-128-gcm', password='wrong-size')))

    def test_unsafe_provider_inputs_and_large_files_fail_closed(self):
        outside = self.home / 'secret.yaml'
        outside.write_text('proxies: []')
        self.write('nested/placeholder.yaml', '{}')
        (self.root / 'nested/linked.yaml').symlink_to(outside)
        (self.root / 'redirect').symlink_to(self.home)
        for name in ('../secret.yaml', str(outside), 'nested/linked.yaml', 'redirect/secret.yaml', 'profiles/fixture.yaml'):
            with self.subTest(name=name):
                self.fixture(**{'proxy-providers': {'p': {'type': 'file', 'path': name}}})
                with self.assertRaises(ActionRequired) as failed:
                    network.catalog()
                self.assertNotIn(str(self.home), str(failed.exception))
        with outside.open('wb') as file:
            file.truncate(LIMIT + 1)
        with self.assertRaisesRegex(ActionRequired, '读取限制'):
            network.catalog(outside)

    def test_landing_rejects_dns_tun_dialer_group_and_invalid_endpoints(self):
        base = self.request['landing']
        for changes in ({'dns': {}}, {'tun': {}}, {'dialer-proxy': 'DIRECT'}, {'headers': {'routing-mark': 1}},
                        {'type': 'direct'}, {'server': 'example.test'}, {'port': True}, {'port': 65536}):
            with self.subTest(changes=changes), self.assertRaises(ActionRequired):
                network.validate_landing({**base, **changes})

    def test_pinned_domain_and_timezone_use_distinct_hops(self):
        request = dict(self.request, landing=dict(type='trojan', server='gateway.example', port=443, password='demo'))
        answer = {'Status': 0, 'Answer': [{'type': 1, 'data': '1.1.1.1'}]}
        meta = {'country': 'FR', 'city': 'Paris', 'loc': '48.86,2.35'}
        report = dict(meta, ip='8.8.8.8', timezone='Europe/Paris', org='not displayed')
        with patch.object(egress, 'fetch', side_effect=[answer, report]) as fetch:
            measured = egress.measure(request)
        (first, url), (both, ip_url) = [call.args for call in fetch.call_args_list]
        self.assertEqual(both[:-1], first)
        self.assertEqual(both[-1]['dialer-proxy'], first[0]['name'])
        self.assertEqual(both[-1]['sni'], 'gateway.example')
        self.assertEqual(measured['landing']['server'], '1.1.1.1')
        self.assertEqual(measured['egress_ip'], '8.8.8.8')
        self.assertEqual(measured['timezone'], 'Europe/Paris')
        self.assertEqual(measured['meta'], meta)
        self.assertEqual(egress.location(dict(country='invalid', city='bad\ncity', loc='91,182')), {})
        self.assertNotIn('demo', url + ip_url)
        with self.assertRaises(ActionRequired):
            network.selection(dict(measured, source_digest='changed'))
        for result in ({'ip': '127.0.0.1', 'timezone': 'Europe/Paris'}, {'ip': '8.8.8.8', 'timezone': 'bad/timezone'}):
            with patch.object(egress, 'fetch', side_effect=[answer, result]), self.assertRaises(ActionRequired):
                egress.measure(request)
        with patch.object(egress, 'fetch') as fetch, self.assertRaises(ActionRequired):
            egress.measure(dict(request, landing=dict(request['landing'], type='hysteria2')))
        fetch.assert_not_called()

    def test_two_vps_pin_domains_and_only_resolve_first_locally(self):
        first = dict(type='trojan', server='first.example', password='fixture', port=443)
        request = dict(first_hop=first, landing=dict(type='socks5', server='exit.example', port=1080))
        answer = {'Status': 0, 'Answer': [{'type': 1, 'data': '1.1.1.1'}]}
        with patch.object(socket, 'getaddrinfo', return_value=[(0, 0, 0, '', ('8.8.4.4', 0))]) as dns, \
                patch.object(egress, 'fetch', side_effect=[answer, {'ip':'8.8.8.8', 'timezone':'Europe/Paris'}]) as fetch:
            measured = egress.measure(request)
        dns.assert_called_once_with('first.example', None, socket.AF_INET, socket.SOCK_STREAM)
        (hops, url), (both, _) = [call.args for call in fetch.call_args_list]
        self.assertEqual(hops[0]['sni'], 'first.example')
        self.assertEqual(hops[0]['server'], '8.8.4.4')
        self.assertIn('exit.example', url)
        self.assertEqual(both[:-1], hops)
        self.assertEqual(both[-1]['dialer-proxy'], hops[0]['name'])
        self.assertEqual(network.selection(measured)[1], measured['first_hop'])
        with self.assertRaises(ActionRequired):
            network.selection(dict(measured, first_hop=dict(measured['first_hop'], password='changed')))
        with patch.object(egress, 'fetch') as fetch:
            for bad in (dict(server='127.0.0.1'), dict(server='10.0.0.8'), {'dialer-proxy':'DIRECT'}):
                with self.assertRaises(ActionRequired):
                    egress.measure(dict(request, first_hop={**first, **bad}))
            with self.assertRaises(ActionRequired):
                egress.measure(dict(first_hop=dict(type='http',server='8.8.4.4',port=8080),
                                    landing=dict(type='hysteria2',server='1.1.1.1',port=443,password='demo')))
            fetch.assert_not_called()

    def test_host_script_static_proof_and_replay(self):
        self.write('config.yaml', {'mode': 'rule', 'mixed-port': 7890})
        self.write('profiles.yaml', 'current: fixture\nitems:\n- {uid: fixture, type: remote, file: fixture.yaml}\n'
                   '- {uid: Script, type: script, file: custom.js}\n')
        protected = network.runtime.required_rules()
        pin = f'IP-CIDR,{LANDING_IP}/32,{NODE},no-resolve'
        base = dict(SUBSCRIPTION, proxies=SUBSCRIPTION['proxies'][:1],
                    rules=['DOMAIN,example.org,DIRECT', *protected, pin, 'MATCH,DIRECT'])
        self.fixture(**base)
        sites = ['GEOSITE,' + s + ',Global Choice' for s in ('google', 'google-gemini', 'youtube')]
        effective = dict(base, rules=sites + ['DOMAIN,example.org,Global Choice', *protected, pin, 'MATCH,DIRECT'])
        self.write('clash-verge.yaml', effective)
        source = r'''function main(config) {
          const target = "Global Choice";
          if (!config["proxy-groups"]?.some(group => group.name === target) || !Array.isArray(config.rules)) {
            return config;
          }
          const googleKeywords = /^(abc|xyz)$/i;
          const googleDomain = /(?:^|\.)(?:abc[a-z0-9-]*|xyz[0-3])\.|(?:^|\.)(?:example\.org|example\.net)$/i;
          const otherGoogleDomains = new Set(`
            example.edu example.test
          `.trim().split(/\s+/));
          const siteRules = ["google", "google-gemini", "youtube"].map(site => `GEOSITE,${site},${target}`);
          const rules = config.rules.map(rule => {
            const parts = rule.split(",");
            const [type, value, policy] = parts.map(part => part.trim());
            const googleRule = policy === "Other" ||
              (type === "DOMAIN-KEYWORD" && googleKeywords.test(value)) ||
              ((type === "DOMAIN" || type === "DOMAIN-SUFFIX") &&
                (googleDomain.test(value) || otherGoogleDomains.has(value.toLowerCase()))) ||
              (type === "IP-CIDR" && ["192.0.0.0/16", "198.51.0.0/16"].includes(value));
            if (googleRule && policy !== target) { parts[2] = target; return parts.join(","); }
            return rule;
          });
          config.rules = siteRules.concat(rules.filter(rule => !siteRules.includes(rule)));
          return config;
        }'''
        path = self.write('profiles/custom.js', source)
        request = dict(self.request, source_digest=network.node_digest(base['proxies'][0]))
        self.start_patch(patch.object(network.clash, 'require_verge_closed'))
        def validate(root, stage, providers, core):
            candidate = network.helper('parse', (stage / 'candidate.yaml').read_bytes())
            self.assertEqual(candidate['rules'][:3], sites)
            self.assertTrue(network.runtime.protected_rules(candidate['rules']))
            self.assertIn('DOMAIN,example.org,Global Choice', candidate['rules'])
        self.start_patch(patch.object(network.clash, 'offline_validate', side_effect=validate))
        plan = network._plan(request, host_port=41788)[0]
        self.assertFalse(hosts.access(self.home)[0])
        self.assertTrue(plan.changed)
        with self.assertRaises(hosts.Problem):
            hosts.group_options()
        with self.assertRaisesRegex(ActionRequired, '自定义覆写脚本'):
            network._plan(self.request)
        for bad in (source.replace('const target', 'if(config.listeners) config.proxies=[]; const target'),
                    source.replace('example.edu', '${config.listeners=[]}'),
                    source.replace('example.edu', 'claude.ai'), source.replace('"Other"', '"REJECT"'),
                    source.replace('return rule;', 'return rule;\n// x\u2028config.listeners = [];'),
                    source.replace('!siteRules.includes(rule)', 'false')):
            path.write_text(bad)
            self.assertTrue(hosts.access(self.home)[0])
            with self.assertRaises(ActionRequired):
                network._plan(request, host_port=41788)
        path.write_text(source.replace('"Other"', f'"{NODE}"'))
        self.assertFalse(hosts.route_options(self.root)['compatible'])
        with self.assertRaises(network.clash.SetupError):
            network.clash.apply_network(plan, self.home / 'backup', maintenance_confirmed=True)
        path.write_text(source)
        self.write('clash-verge.yaml', dict(effective, proxies=[]))
        self.assertTrue(hosts.access(self.home)[0])
        with self.assertRaises(network.clash.SetupError):
            network.clash.apply_network(plan, self.home / 'backup', maintenance_confirmed=True)
        self.write('clash-verge.yaml', effective)
        network.clash.apply_network(plan, self.home / 'backup', maintenance_confirmed=True)
        self.assertFalse(network._plan(request, host_port=41788)[0].changed)

    def test_host_script_literal_prefixes_and_profile_scope(self):
        self.write('config.yaml', {'mode': 'rule', 'mixed-port': 7890})
        self.write('profiles.yaml', 'current: fixture\nitems:\n'
                   '- {uid: fixture, type: remote, file: fixture.yaml, option: {script: local}}\n'
                   '- {uid: Script, type: script, file: global.js}\n'
                   '- {uid: local, type: script, file: local.js}\n')
        global_script = self.write('profiles/global.js', 'function main(config) { return config; }')
        self.fixture(proxies=SUBSCRIPTION['proxies'][:1])
        site = 'GEOSITE,google,Global Choice'
        effective = dict(SUBSCRIPTION, proxies=SUBSCRIPTION['proxies'][:1], rules=[site, 'MATCH,Global Choice'])
        self.write('clash-verge.yaml', effective)
        request = dict(self.request, source_digest=network.node_digest(SUBSCRIPTION['proxies'][0]))
        self.start_patch(patch.object(network.clash, 'offline_validate'))
        for expression in (f'config.rules.unshift("{site}")', f'config.rules = ["{site}", ...config.rules]',
                           f'config.rules = ["{site}"].concat(config.rules)'):
            self.write('profiles/local.js', 'function main(config) { ' + expression + '; return config; }')
            self.assertFalse(hosts.access(self.home)[0])
            self.assertTrue(network._plan(request, host_port=41788)[0].changed)
        global_script.write_text('function main(config){ if (config.listeners) config.proxies=[]; return config; }')
        self.assertTrue(hosts.access(self.home)[0])
        with self.assertRaises(ActionRequired):
            network._plan(request, host_port=41788)

    def test_host_route_is_private_pinned_idempotent_and_protected(self):
        self.write('config.yaml', {'mode': 'rule', 'mixed-port': 7890})
        self.fixture(proxies=SUBSCRIPTION['proxies'][:1])
        request = dict(self.request, source_digest=network.node_digest(SUBSCRIPTION['proxies'][0]))
        self.start_patch(patch.object(network.clash, 'require_verge_closed'))
        self.start_patch(patch.object(network.clash, 'offline_validate'))
        plan, chain, first, _ = network._plan(request, host_port=41788)
        self.assertTrue(plan.changed)
        network.clash.apply_network(plan, self.home / 'backup', maintenance_confirmed=True)
        path = next((self.root / 'profiles').glob('m-asvm-*.yaml'))
        self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)
        self.assertEqual(set(network.helper('parse', path.read_bytes())), {'listeners'})
        data = network.helper('host-options', b'', self.root)['candidate']
        self.assertTrue(network.runtime.protected_rules(data['rules']))
        self.assertIn(first, data['proxies'])
        self.assertEqual(data['listeners'][0]['listen'], '127.0.0.1')
        self.assertEqual(data['listeners'][0]['proxy'], plan.group)
        self.assertEqual(data['proxies'][-1]['dialer-proxy'], chain[-1])
        self.assertIn(plan.group, hosts.group_options()[0].values())
        self.assertFalse(network._plan(request, host_port=41788)[0].changed)
        path = next((self.root / 'profiles').glob('p-asvm-*.yaml'))
        data = network.helper('parse', path.read_bytes())
        data['append'][-1]['dialer-proxy'] = 'DIRECT'
        path.write_text(json.dumps(data))
        with self.assertRaises(ActionRequired):
            network._plan(request, host_port=41788)

    def test_sequences_keep_refresh_and_shared_defaults_across_hosts_and_vm(self):
        self.write('config.yaml', {'mode': 'rule', 'mixed-port': 7890})
        self.fixture(proxies=SUBSCRIPTION['proxies'][:1], rules=network.runtime.required_rules())
        default = self.write('profiles/default.yaml', {'prepend': [], 'append': [
            dict(SUBSCRIPTION['proxies'][0], name='kept')], 'delete': ['deleted']})
        shared = self.write('profiles/shared.yaml', 'prepend: ["DOMAIN,example.test,REJECT"]\nappend: []\ndelete: []\n')
        original = default.read_bytes(), shared.read_bytes()
        self.write('profiles.yaml', {'current': 'fixture', 'items': [
            {'uid': 'fixture', 'type': 'remote', 'file': 'fixture.yaml', 'option': {'rules': 'shared'}},
            {'uid': 'other', 'type': 'remote', 'file': 'other.yaml', 'option': {'rules': 'shared'}},
            {'uid': 'Proxies', 'type': 'proxies', 'file': 'default.yaml'},
            {'uid': 'shared', 'type': 'rules', 'file': 'shared.yaml'}]})
        self.start_patch(patch.object(network.clash, 'require_verge_closed'))
        self.start_patch(patch.object(network.clash, 'offline_validate'))
        request = dict(self.request, source_digest=network.node_digest(SUBSCRIPTION['proxies'][0]))
        plans = [(request, 41788), (dict(request, env='blue'), 41789), (request, None)]
        for spec, port in plans:
            plan = network._plan(spec, host_port=port)[0]
            self.assertTrue(plan.changed)
            network.clash.apply_network(plan, self.home / 'backup', maintenance_confirmed=True)
        self.assertEqual((default.read_bytes(), shared.read_bytes()), original)
        for spec, port in plans:
            self.assertFalse(network._plan(spec, host_port=port)[0].changed)
        for path in (self.root / 'profiles').glob('?-asvm-*.yaml'):
            ext = network.helper('parse', path.read_bytes())
            self.assertEqual(set(ext), {'listeners'} if path.name.startswith('m-') else {'prepend', 'append', 'delete'})
        self.fixture(proxies=[dict(SUBSCRIPTION['proxies'][0], name=n) for n in ('new', 'deleted')],
                     rules=['MATCH,DIRECT'], **{'proxy-groups': [{'name': 'fresh', 'type': 'select', 'proxies': ['new']}]})
        data = network.helper('host-options', b'', self.root)['candidate']
        self.assertEqual({item['port'] for item in data['listeners']}, {41788, 41789})
        self.assertEqual([p['name'] for p in data['proxies'][:2]], ['new', 'kept'])
        self.assertEqual(data['proxy-groups'][0]['name'], 'fresh')
        self.assertTrue(network.runtime.protected_rules(data['rules']))
        self.assertEqual(data['rules'][-2:], ['DOMAIN,example.test,REJECT', 'MATCH,DIRECT'])
        self.assertEqual(sum(LANDING_IP in rule for rule in data['rules']), 1)
        self.assertEqual(len(data['rules']), len(network.runtime.required_rules()) + 3)

    def test_verge_saved_sequences_preserve_entries_and_comments(self):
        self.write('config.yaml', {'mode': 'rule', 'mixed-port': 7890})
        self.fixture(proxies=SUBSCRIPTION['proxies'][:1])
        self.start_patch(patch.object(network.clash, 'require_verge_closed'))
        self.start_patch(patch.object(network.clash, 'offline_validate'))
        request = dict(self.request, source_digest=network.node_digest(SUBSCRIPTION['proxies'][0]))
        fields = {'rules': ('prepend', 'DOMAIN,example.test,REJECT'),
                  'proxies': ('append', dict(SUBSCRIPTION['proxies'][0], name='kept')),
                  'groups': ('append', {'name': 'existing', 'type': 'select', 'proxies': ['kept']})}
        self.write('profiles.yaml', {'current': 'fixture', 'items': [
            {'uid': 'fixture', 'type': 'remote', 'file': 'fixture.yaml', 'option': {k: k for k in fields}},
            *[{'uid': k, 'type': k, 'file': k+'.yaml'} for k in fields]]})
        for style in ('block', 'flow', 'empty'):
            with self.subTest(style=style):
                for k, (field, value) in fields.items():
                    entry = json.dumps(value)
                    saved = {'block': f'{field}:\n- {entry} # keep\n', 'empty': '---\n',
                             'flow': f'{field}: [\n  {entry}, # keep\n]\n'}[style]
                    self.write('profiles/'+k+'.yaml', saved)
                for port in (41788, None):
                    plan = network._plan(request, host_port=port)[0]
                    network.clash.apply_network(plan, self.home / 'backup', maintenance_confirmed=True)
                    self.assertFalse(network._plan(request, host_port=port)[0].changed)
                for k, (field, value) in fields.items():
                    path = self.root / 'profiles' / (k+'.yaml')
                    ext = network.helper('parse', path.read_bytes())
                    self.assertEqual(set(ext), {'prepend', 'append', 'delete'})
                    if style != 'empty':
                        self.assertIn('# keep', path.read_text())
                        self.assertIn(value, ext[field])

    def test_shared_profile_listener_by_uid_or_file_stays_live(self):
        self.write('config.yaml', {'mode': 'rule', 'mixed-port': 7890})
        self.start_patch(patch.object(network.clash, 'offline_validate'))
        first = dict(name=NODE, type='socks5', server='127.0.0.1', port=1080, udp=True)
        self.fixture(proxies=[first])
        request = dict(self.request, source_digest=network.node_digest(first))
        udp = dict(request, landing=dict(type='hysteria2', server=LANDING_IP, port=443, password='fixture'))
        listener = dict(name='other', type='mixed', listen='127.0.0.1', port=41002, proxy='DIRECT')
        for ref in ('shared', 'alias'):
            with self.subTest(ref=ref):
                self.write('profiles/shared.yaml', {'listeners': [listener]})
                self.write('profiles.yaml', {'current': 'fixture', 'items': [
                    {'uid': 'fixture', 'type': 'remote', 'file': 'fixture.yaml', 'option': {'merge': 'shared'}},
                    {'uid': 'second', 'type': 'local', 'file': 'second.yaml', 'option': {'merge': ref}},
                    {'uid': 'shared', 'type': 'merge', 'file': 'shared.yaml'},
                    *([{'uid': 'alias', 'type': 'merge', 'file': 'shared.yaml'}] if ref == 'alias' else [])]})
                before = self.snapshot()
                self.assertTrue(network.helper('host-options', b'', self.root)['inherited'])
                with self.assertRaisesRegex(ActionRequired, '监听'):
                    network._plan(request, host_port=41788)
                with self.assertRaisesRegex(ActionRequired, '共享扩展'):
                    network._plan(udp)
                with self.assertRaisesRegex(hosts.Problem, '双跳部署'):
                    hosts.group_options(new_listener=True)
                self.assertTrue(network._plan(request)[0].changed)
                self.assertEqual(self.snapshot(), before)
                entry = network.route_input(udp, None)[0]['route']['listeners']
                shared = self.write('profiles/shared.yaml', {'listeners': [listener, entry]})
                plan = network._plan(udp)[0]
                self.assertNotIn('profiles/shared.yaml', dict(plan.changes))
                self.start_patch(patch.object(network.clash, 'require_verge_closed'))
                network.clash.apply_network(plan, self.home / 'backup', maintenance_confirmed=True)
                shared.write_text(json.dumps({'listeners': [dict(listener, name='updated'), entry]}))
                data = network.helper('host-options', b'', self.root)['candidate']
                self.assertEqual(data['listeners'][0]['name'], 'updated')
                self.assertFalse(network._plan(udp)[0].changed)
                # Reset only the synthetic working files for the next registry variant.
                for path in (self.root / 'profiles').glob('?-asvm-*.yaml'):
                    path.unlink()

    def test_manual_guidance_only_uses_pinned_ips_and_fixed_literals(self):
        first = dict(type='vmess', server='entry.example', tls=True, alterId=0, cipher='auto', uuid='sensitive')
        landing = dict(type='vless', server='1.1.1.1', tls=True, **{'client-fingerprint': 'chrome',
            'reality-opts': {'public-key': 'sensitive', 'short-id': ''}, 'flow': 'xtls-rprx-vision'})
        original = dict(first_hop=first, landing=landing)
        measured = dict(original, first_hop=dict(first, server='8.8.4.4', servername='entry.example'))
        hints = str(egress.manual_guidance(original, measured))
        for text in ('8.8.4.4', 'tls: true', 'alterId: 0', 'cipher: auto', 'servername', 'short-id: ""',
                     'client-fingerprint: chrome', 'flow: xtls-rprx-vision'):
            self.assertIn(text, hints)
        for private in ('entry.example', '1.1.1.1', 'sensitive'):
            self.assertNotIn(private, hints)
        measured['landing'] = dict(landing, flow='private', **{'client-fingerprint': 'private'})
        self.assertNotIn('private', str(egress.manual_guidance(original, measured)))

    def test_vm_and_host_protection_conflict_keeps_both_profiles_intact(self):
        self.write('config.yaml', {'mode': 'rule', 'mixed-port': 7890})
        self.start_patch(patch.object(network.clash, 'require_verge_closed'))
        self.start_patch(patch.object(network.clash, 'offline_validate'))
        request = dict(self.request, source_digest=network.node_digest(SUBSCRIPTION['proxies'][0]))
        protected = '160.79.104.0'
        self.fixture(proxies=SUBSCRIPTION['proxies'][:1], rules=[
            f'IP-CIDR,{protected}/32,asvm-vm-one,no-resolve', 'MATCH,DIRECT'])
        with self.assertRaisesRegex(ActionRequired, '已有 VM'):
            network._plan(request, host_port=41788)
        self.fixture(proxies=SUBSCRIPTION['proxies'][:1])
        plan = network._plan(request, host_port=41788)[0]
        network.clash.apply_network(plan, self.home / 'backup', maintenance_confirmed=True)
        before = self.snapshot()
        with self.assertRaisesRegex(ActionRequired, '防直连规则冲突'):
            network.preview(dict(request, landing=dict(request['landing'], server=protected)))
        self.assertEqual(before, self.snapshot())

    def test_shared_listener_selector_and_unrelated_group(self):
        self.write('config.yaml', {'mixed-port': 7890})
        self.start_patch(patch.object(network.clash, 'offline_validate'))
        first = {'name': 'Work', 'type': 'select', 'proxies': [NODE]}
        second = {'name': 'NY', 'type': 'select', 'proxies': ['Work']}
        listener = dict(name='existing', type='mixed', listen='127.0.0.1', port=41002)
        for target in ('Work', 'NY', 'DIRECT'):
            with self.subTest(target=target):
                self.fixture(**{'proxy-groups': [first, second]}, listeners=[dict(listener, proxy=target)])
                before = self.snapshot()
                if target == 'DIRECT':
                    self.assertTrue(network.preview(self.request)['changed'])
                else:
                    with self.assertRaisesRegex(ActionRequired, '监听'):
                        network.preview(self.request)
                self.assertEqual(before, self.snapshot())
        self.fixture(**{'proxy-groups': [SUBSCRIPTION['proxy-groups'][0], first, second]},
                     listeners=[dict(listener, proxy='NY')])
        self.assertTrue(network.preview(self.request)['changed'])

    def test_shared_host_selector_without_current_listener(self):
        self.write('config.yaml', {'mixed-port': 7890})
        self.start_patch(patch.object(network.clash, 'offline_validate'))
        work, ny = Mock(), Mock()
        for host, group, port in ((work, 'Work', 41001), (ny, 'NY', 41002)):
            host.name = group.lower()
            host.config = self.home / host.name
            host.config.touch(mode=0o600)
            host.data.return_value = (None, None, None, port, None, group)
        self.start_patch(patch.object(hosts.envs, 'discover', return_value=[work, ny]))
        for name in ('Work', 'NY', 'Ordinary'):
            with self.subTest(name=name):
                self.fixture(**{'proxy-groups': [dict(name=name, type='select', proxies=[NODE])]})
                before = self.snapshot()
                if name == 'Ordinary':
                    self.assertTrue(network.preview(self.request)['changed'])
                else:
                    with self.assertRaisesRegex(ActionRequired, '主机'):
                        network.preview(self.request)
                self.assertEqual(before, self.snapshot())

    def test_vm_preserves_both_host_rule_prefixes(self):
        self.write('config.yaml', {'mixed-port': 7890})
        self.start_patch(patch.object(network.clash, 'offline_validate'))
        self.write('profiles.yaml', {'current': 'fixture', 'items': [
            {'uid': 'fixture', 'type': 'remote', 'file': 'fixture.yaml', 'option': {'rules': 'private'}},
            {'uid': 'private', 'type': 'rules', 'file': 'rules.yaml'}]})
        current = network.runtime.required_rules()
        legacy = [r for r in current if '153.61.224.0/22' not in r]
        self.assertEqual((len(legacy), len(current)), (15, 16))
        for policy in (legacy, current):
            with self.subTest(size=len(policy)):
                self.write('profiles/rules.yaml', {'prepend': policy + ['DOMAIN,keep.test,DIRECT']})
                before = self.snapshot()
                plan = network._plan(self.request)[0]
                rows = network.helper('parse', dict(plan.changes)['profiles/rules.yaml'])['prepend']
                self.assertEqual(rows[:len(policy)], policy)
                self.assertIn(LANDING_IP, rows[len(policy)])
                self.assertEqual(rows[len(policy) + 1:], ['DOMAIN,keep.test,DIRECT'])
                for ip in ('160.79.104.1', '153.61.224.1'):
                    with self.assertRaisesRegex(ActionRequired, '防直连规则冲突'):
                        network.preview(dict(self.request, landing=dict(self.request['landing'], server=ip)))
                self.assertEqual(before, self.snapshot())

    def test_shared_host_upgrade_preserves_existing_vm_and_rule_tail(self):
        self.write('config.yaml', {'mixed-port': 7890})
        self.start_patch(patch.object(network.clash, 'offline_validate'))
        self.start_patch(patch.object(network.clash, 'check_port'))
        self.write('profiles.yaml', {'current': 'fixture', 'items': [
            {'uid': 'fixture', 'type': 'remote', 'file': 'fixture.yaml', 'option': {'rules': 'private'}},
            {'uid': 'private', 'type': 'rules', 'file': 'rules.yaml'}]})
        policy = network.runtime.required_rules()
        legacy = [r for r in policy if '153.61.224.0/22' not in r]
        request = dict(self.request, source_digest=network.node_digest(SUBSCRIPTION['proxies'][0]))
        for ip in (LANDING_IP, '153.61.224.1'):
            tail = [f'IP-CIDR,{ip}/32,{NODE},no-resolve', 'DOMAIN,keep.test,DIRECT']
            self.write('profiles/rules.yaml', {'prepend': legacy + tail})
            before = self.snapshot()
            binding = dict(LANDING_IP=ip, FIRST_HOP_SHA256=sha256(NODE.encode()).hexdigest())
            with patch('vmsetup.instances.control_profiles', return_value=[binding]):
                if ip == LANDING_IP:
                    plan = network._plan(request, host_port=41788)[0]
                    rows = network.helper('parse', dict(plan.changes)['profiles/rules.yaml'])['prepend']
                    self.assertEqual(rows, policy + tail)
                else:
                    with self.assertRaisesRegex(ActionRequired, '已有 VM'):
                        network._plan(request, host_port=41788)
            self.assertEqual(before, self.snapshot())

    def test_shared_vm_port_allows_distinct_pins_but_not_selector_pollution(self):
        self.write('config.yaml', {'mixed-port': 7890})
        self.start_patch(patch.object(network.clash, 'offline_validate'))
        self.start_patch(patch.object(network.clash, 'require_verge_closed'))
        self.start_patch(patch.object(hosts, 'host_ports', return_value={41001, 41002}))
        binding = dict(ENV_NAME='one', LIMA_INSTANCE='one', HOST_PROXY_PORT='7890',
                       LANDING_IP=LANDING_IP, FIRST_HOP_SHA256=sha256(NODE.encode()).hexdigest())
        self.start_patch(patch('vmsetup.instances.control_profiles', return_value=[binding]))
        request = dict(self.request, env='two', maintenance=True,
                       landing=dict(self.request['landing'], server='203.0.113.18'))
        group = dict(name='Fixed', type='select', proxies=[NODE])
        rules = [f'IP-CIDR,{LANDING_IP}/32,Fixed,no-resolve', 'MATCH,DIRECT']
        self.fixture(rules=rules, **{'proxy-groups': [group]})
        before = self.snapshot()
        with self.assertRaisesRegex(ActionRequired, '已有 VM 的固定首跳'):
            network.ensure_first_hop(request)
        self.assertEqual(before, self.snapshot())
        self.fixture(rules=rules, **{'proxy-groups': [SUBSCRIPTION['proxy-groups'][0], group]})
        with self.assertRaisesRegex(ActionRequired, '重新打开'):
            network.ensure_first_hop(request)
        self.assertFalse(network.preview(self.request)['changed'])
        self.assertFalse(network.preview(request)['changed'])

    def missing_udp_listener(self):
        first = dict(name=NODE, type='socks5', server='192.0.2.25', port=1080, udp=True)
        self.fixture(proxies=[first])
        self.write('config.yaml', {'mixed-port': 7890})
        self.start_patch(patch.object(network.clash, 'offline_validate'))
        self.start_patch(patch.object(network.clash, 'check_port'))
        self.start_patch(patch.object(network.clash, 'require_verge_closed'))
        self.start_patch(patch.object(hosts, 'host_ports', return_value=set()))
        request = dict(self.request, maintenance=True, source_digest=network.node_digest(first),
                       landing=dict(type='hysteria2', server=LANDING_IP, port=443, password='fixture'))
        plan, chain, _, _ = network._plan(request)
        network.clash.apply_network(plan, self.home / 'backup', maintenance_confirmed=True)
        next((self.root / 'profiles').glob('m-asvm-*.yaml')).write_text('listeners: []\n')
        ctx = guest._paths(request['env'])
        for key in ('profile_dir', 'state_dir'):
            ctx[key].mkdir(mode=0o700, parents=True)
        ports = {'SSH_LOCAL_PORT': 22001, 'BROWSER_VNC_PORT': 22002}
        profile = guest._host_profile(dict(ctx, guest_uid=501, ports=ports, host_port=plan.port,
                                            egress_ip=request['egress_ip'], timezone='Etc/UTC',
                                            landing=request['landing'], udp_group=plan.group,
                                            first_hop_sha256=sha256(chain[-1].encode()).hexdigest()))
        config = ctx['state_dir'] / 'env.sh'
        config.write_bytes(profile)
        config.chmod(0o600)
        owner = dict(version=1, ports=ports, host_port=plan.port, profiles=[sha256(profile).hexdigest()])
        ctx['marker'].write_text(json.dumps(owner))
        ctx['marker'].chmod(0o600)
        return request, plan.port, ctx['marker'], config

    def test_udp_listener_restore_only_own_reservations(self):
        request, port, _, _ = self.missing_udp_listener()
        preview = network.preview(request)
        self.assertEqual(preview['port'], port)
        with self.assertRaisesRegex(ActionRequired, '已备份并写入'):
            network.ensure_first_hop(request, expected_fingerprint=preview['fingerprint'])
        self.assertFalse(network.preview(request)['changed'])

    def test_udp_listener_restore_without_controller_requires_matching_source(self):
        request, port, marker, config = self.missing_udp_listener()
        config.unlink()
        source = marker.parent / (request['env'] + '.yaml')
        source.write_bytes(b'fixture')
        owner = json.loads(marker.read_text())
        owner['yaml_sha256'] = sha256(source.read_bytes()).hexdigest()
        marker.write_text(json.dumps(owner))
        self.assertEqual(network.preview(request)['port'], port)
        source.write_bytes(b'changed')
        with self.assertRaises(ActionRequired):
            network.preview(request)

    def test_udp_listener_restore_rejects_foreign_or_unverified_sources(self):
        request, port, marker, config = self.missing_udp_listener()
        before = self.snapshot()
        with self.assertRaises(ActionRequired):
            network.preview(dict(request, create=True))
        with patch.object(hosts, 'host_ports', return_value={port}), self.assertRaises(ActionRequired):
            network.preview(request)
        other = config.parent.parent / 'other-vm' / 'env.sh'
        other.parent.mkdir(mode=0o700)
        for data in (config.read_bytes(), b'ENV_NAME=other\nLIMA_INSTANCE=other\nHOST_PROXY_PORT=%d\n' % port,
                     b'ENV_NAME=other\nLIMA_INSTANCE=other\nSSH_LOCAL_PORT=%d\n' % port):
            other.write_bytes(data)
            other.chmod(0o600)
            with self.assertRaises(ActionRequired):
                network.preview(request)
        other.unlink()
        config.write_bytes(config.read_bytes() + b'# unrecorded change\n')
        with self.assertRaises(ActionRequired):
            network.preview(request)
        marker.unlink()
        with self.assertRaises(ActionRequired):
            network.preview(request)
        self.assertEqual(before, self.snapshot())

    def test_udp_listener_restore_rechecks_other_owner_under_lock(self):
        request, port, marker, _ = self.missing_udp_listener()
        preview = network.preview(request)
        before = self.snapshot()

        @contextmanager
        def locked(_):
            other = marker.parent.parent / 'other' / marker.name
            other.parent.mkdir(mode=0o700)
            other.write_text(json.dumps(dict(version=1, ports={}, host_port=port)))
            yield

        with patch.object(network.install, 'install_lock', locked), patch.object(network.clash, 'apply_network') as apply:
            with self.assertRaises(ActionRequired):
                network.ensure_first_hop(request, expected_fingerprint=preview['fingerprint'])
            apply.assert_not_called()
        self.assertEqual(before, self.snapshot())

    def test_vm_write_rechecks_shared_state_under_lock(self):
        self.write('config.yaml', {'mixed-port': 7890})
        self.start_patch(patch.object(network.clash, 'offline_validate'))
        self.start_patch(patch.object(hosts, 'host_ports', return_value=set()))
        apply = self.start_patch(patch.object(network.clash, 'apply_network'))
        for drift in ('binding', 'forward', 'config'):
            with self.subTest(drift=drift):
                self.write('config.yaml', {'mixed-port': 7890})

                @contextmanager
                def locked(_):
                    if drift == 'config':
                        self.write('config.yaml', {'mixed-port': 7891})
                    profile = dict(ENV_NAME='other', LIMA_INSTANCE='other', HOST_PROXY_PORT='7890',
                                   LANDING_IP='203.0.113.55', FIRST_HOP_SHA256='a' * 64)
                    with patch('vmsetup.instances.control_profiles', return_value=[profile] if drift == 'binding' else []), \
                            patch.object(guest, 'vm_ports', return_value=({7890} if drift == 'forward' else set(), {7890})):
                        yield
                with patch.object(network.install, 'install_lock', locked), self.assertRaises(ActionRequired):
                    network.ensure_first_hop(dict(self.request, maintenance=True))
                apply.assert_not_called()

    def test_existing_vm_pinned_selector_is_not_changed_by_another_deployment(self):
        self.write('config.yaml', {'mode': 'rule', 'mixed-port': 7890})
        self.fixture(proxies=SUBSCRIPTION['proxies'][:1],
                     rules=[f'IP-CIDR,{LANDING_IP}/32,Specific,no-resolve', 'MATCH,DIRECT'],
                     **{'proxy-groups': [{'name': 'Specific', 'type': 'select', 'proxies': [NODE]}]})
        directory = self.home / 'DevTools/state/legacy-vm'
        directory.mkdir(mode=0o700, parents=True)
        (directory / 'ctl.sh').write_text('fixture')
        (directory / 'ctl.sh').chmod(0o700)
        (directory / 'env.sh').write_text(
            'ENV_NAME=legacy\nSTATE_DIR="$HOME/DevTools/state/legacy-vm"\n'
            'LIMA_BIN=/fake/bin/limactl\nLIMA_HOME=/fake/lima\nLIMA_INSTANCE=legacy\n'
            f'HOST_PROXY_PORT=7890\nLANDING_IP={LANDING_IP}\nFIRST_HOP_SHA256={sha256(NODE.encode()).hexdigest()}\n')
        (directory / 'env.sh').chmod(0o600)
        self.start_patch(patch.object(network.clash, 'offline_validate'))
        self.assertFalse(network.preview(self.request)['changed'])
        before = self.snapshot()
        with self.assertRaisesRegex(ActionRequired, '已有 VM 的固定首跳'):
            network._plan(dict(self.request, source_digest=network.node_digest(SUBSCRIPTION['proxies'][0])), host_port=41788)
        self.assertEqual(before, self.snapshot())
        (directory / 'env.sh').unlink()
        self.assertTrue(network._plan(dict(self.request, source_digest=network.node_digest(SUBSCRIPTION['proxies'][0])),
                                      host_port=41788)[0].changed)

    def test_block_shadowing_merge_and_script_without_writing(self):
        self.write('config.yaml', {'mode': 'rule', 'mixed-port': 7890})
        self.write('profiles.yaml', 'current: fixture\nitems:\n'
                   '- {uid: fixture, type: remote, file: fixture.yaml, option: {merge: local}}\n'
                   '- {uid: local, type: merge, file: local.yaml}\n'
                   '- {uid: Script, type: script, file: custom.js}\n')
        self.write('profiles/custom.js', '')
        self.write('profiles/local.yaml', {'rules': ['MATCH,DIRECT']})
        before = self.snapshot()
        with self.assertRaisesRegex(ActionRequired, '整表覆盖'):
            network.preview(self.request)
        self.write('profiles/custom.js', 'function main(config) { throw Error("private"); }')
        with self.assertRaisesRegex(ActionRequired, '自定义覆写脚本'):
            network.preview(self.request)
        self.assertEqual(self.snapshot(), before)
        self.write('profiles/custom.js', '// comment\u2028throw Error("private")')
        self.assertTrue(network.helper('host-options', b'', self.root)['custom'])

    def test_udp_landing_keeps_guest_on_restricted_tcp_tunnel(self):
        key = b64encode(bytes(range(32))).decode()
        wg = {'type': 'wireguard', 'private-key': key, 'public-key': key, 'ip': '10.0.0.2'}
        hy = {'type': 'hysteria2', 'password': 'demo'}
        first = dict(name=NODE, type='socks5', server='127.0.0.1', port=1080, udp=True)
        self.fixture(proxies=[first])
        self.write('config.yaml', {'mode':'rule', 'mixed-port':7890})
        core = os.environ.get('ASVM_TEST_MIHOMO')
        if core:
            self.start_patch(patch.object(network.clash, 'installed_mihomo', return_value=Path(core)))
        else:
            self.start_patch(patch.object(network.clash, 'offline_validate'))
        for proto in (wg, hy):
            landing = dict(proto, port=443, server=LANDING_IP)
            req = dict(self.request, source_digest=network.node_digest(first), landing=landing)
            plan, chain, _, _ = network._plan(req)
            self.assertNotEqual(plan.port, 7890)
            proxy = json.loads(guest._proxy_config({'landing': guest._landing(landing)}))
            self.assertEqual(proxy['proxies'], [dict(name='asvm-landing', type='http', server='127.0.0.1',
                                                      port=guest.TUNNEL_PORT)])
            route = network.dedicated_route(req, chain[-1])
            group = plan.group
            record = {'metadata': {'inboundName': group+'-in', 'specialProxy': group}, 'chains':[group+'-exit',group]}
            inner = {'metadata': {'type':'Inner','network':'udp','destinationIP':LANDING_IP,'destinationPort':443}, 'chains':chain}
            self.assertTrue(network_probe.dedicated_matches(record, [inner], route))
            self.assertFalse(network_probe.dedicated_matches(record, [dict(inner, chains=['DIRECT'])], route))

    def test_preview_requires_confirmation_and_reload_applies_only_profile_overlay(self):
        self.write('config.yaml', {'mixed-port': 7890, 'mode': 'rule'})
        self.fixture(proxies=SUBSCRIPTION['proxies'][:1])
        before = self.snapshot()
        validates = self.start_patch(patch.object(network.clash, 'offline_validate'))
        self.start_patch(patch.object(network.clash, 'require_verge_closed'))
        verify = self.start_patch(patch.object(network, 'verify_connection'))
        plan = network.preview(self.request)
        self.assertTrue(plan['requires_maintenance'])
        self.assertTrue(plan['requires_relaunch'])
        self.assertEqual(plan['port'], 7890)
        self.assertNotIn('secret', json.dumps(plan))
        self.assertNotIn(LANDING_IP, json.dumps(plan))
        self.assertEqual(self.snapshot(), before)
        validates.assert_called_once()
        with self.assertRaisesRegex(ActionRequired, '维护窗口'):
            network.ensure_first_hop(self.request)
        self.assertEqual(self.snapshot(), before)
        self.request['maintenance'] = True
        with self.assertRaisesRegex(ActionRequired, '自确认后发生变化'):
            network.ensure_first_hop(self.request, expected_fingerprint='outdated')
        self.assertEqual(self.snapshot(), before)
        with patch('vmsetup.guest.vm_ports', return_value=({7890},set())), \
                patch('vmsetup.guest.profiles', return_value=self.home / "envs"), \
                self.assertRaisesRegex(ActionRequired, '转发冲突'):
            network.ensure_first_hop(dict(self.request, create=True), expected_fingerprint=plan['fingerprint'])
        self.assertEqual(self.snapshot(), before)
        with self.assertRaisesRegex(ActionRequired, '重新打开'):
            network.ensure_first_hop(self.request, expected_fingerprint=plan['fingerprint'])
        verify.assert_not_called()
        self.assertEqual((self.root / 'profiles/fixture.yaml').read_bytes(), before[Path('profiles/fixture.yaml')])
        overlay = next((self.root / 'profiles').glob('r-asvm-*.yaml')).read_text()
        self.assertIn(f'IP-CIDR,{LANDING_IP}/32,', overlay)
        self.assertNotIn(self.request['egress_ip'], overlay)
        self.assertFalse(network.preview(self.request)['changed'])
        with self.assertRaisesRegex(ActionRequired, '规则冲突'):
            network.preview(dict(self.request, env='another'))
        self.assertEqual(network.ensure_first_hop(self.request), 7890)
        verify.assert_called_once()
        backups = list((self.home / 'DevTools/state/claude-env-kit/clash-backups').glob('*/profiles.yaml'))
        self.assertEqual([path.read_bytes() for path in backups], [before[Path('profiles.yaml')]])

    def test_existing_exact_rule_reuses_real_node_and_leaves_global_group_intact(self):
        self.write('config.yaml', {'mixed-port': 7890, 'mode': 'rule'})
        self.fixture(rules=[f'IP-CIDR,{LANDING_IP}/32,{NODE},no-resolve', 'MATCH,Global Choice'])
        plan = network.preview(self.request)
        self.assertFalse(plan['changed'])
        self.assertEqual(plan['first_hop_sha256'], sha256(NODE.encode()).hexdigest())
        self.fixture(rules=[f'IP-CIDR,{LANDING_IP}/32,Global Choice,no-resolve', 'MATCH,Global Choice'])
        with self.assertRaisesRegex(ActionRequired, '规则冲突'):
            network.preview(self.request)

    def test_authenticated_overlay_is_private_at_atomic_publish_and_backup(self):
        self.write('profiles.yaml', 'current: fixture\nitems:\n'
                   '- {uid: fixture, type: remote, file: fixture.yaml, option: {proxies: local, rules: policy}}\n'
                   '- {uid: policy, type: rules, file: policy.yaml}\n'
                   '- {uid: local, type: proxies, file: local.yaml}\n')
        policy = self.write('profiles/policy.yaml', 'prepend: []\nappend: []\ndelete: []\n')
        original = 'prepend: []\nappend: []\ndelete: []\n'
        overlay = self.write('profiles/local.yaml', original)
        overlay.chmod(0o644)
        self.write('config.yaml', {'mixed-port': 7890, 'mode': 'rule'})
        self.fixture(proxies=SUBSCRIPTION['proxies'][:1])
        self.start_patch(patch.object(network.clash, 'offline_validate'))
        self.start_patch(patch.object(network.clash, 'require_verge_closed'))
        plan = network.preview(self.request)
        self.assertTrue(plan['requires_relaunch'])
        self.assertTrue(plan['requires_maintenance'])
        self.assertEqual(stat.S_IMODE(overlay.stat().st_mode), 0o644)
        self.assertNotIn('synthetic auth', json.dumps(plan))
        swap = network.clash.swap_paths
        modes = []

        def record_publish(left, right):
            modes.append(stat.S_IMODE(left.stat().st_mode))
            swap(left, right)
            modes.append(stat.S_IMODE(right.stat().st_mode))

        with patch.object(network.clash, 'swap_paths', side_effect=record_publish):
            with self.assertRaisesRegex(ActionRequired, '重新打开') as pending:
                network.ensure_first_hop(dict(self.request, maintenance=True))
        self.assertNotIn('synthetic auth', str(pending.exception))
        self.assertEqual(modes, [0o600] * 4)
        self.assertIn('synthetic auth', overlay.read_text())
        backup = (self.home / 'DevTools/state/claude-env-kit/clash-backups')
        copies = list(backup.glob('*/profiles/local.yaml'))
        self.assertEqual(len(copies), 1)
        self.assertEqual(stat.S_IMODE(copies[0].stat().st_mode), 0o600)
        self.assertEqual(copies[0].read_text(), original)

        # Reinstall over the original public content and fail after publication.
        policy.write_text(original)
        overlay.write_text(original)
        overlay.chmod(0o644)
        check = network.clash.check_snapshots
        interrupted = False

        def fail_after_write(root, snapshots):
            nonlocal interrupted
            check(root, snapshots)
            if not interrupted and overlay.read_text() != original:
                self.assertEqual(stat.S_IMODE(overlay.stat().st_mode), 0o600)
                interrupted = True
                raise network.clash.SetupError('fixture post-write check failed')

        with patch.object(network.clash, 'check_snapshots', side_effect=fail_after_write):
            with self.assertRaisesRegex(ActionRequired, '写入未完成') as failed:
                network.ensure_first_hop(dict(self.request, maintenance=True))
        self.assertTrue(interrupted)
        self.assertEqual(policy.read_text(), original)
        self.assertEqual(overlay.read_text(), original)
        self.assertEqual(stat.S_IMODE(overlay.stat().st_mode), 0o644)
        self.assertNotIn('synthetic auth', str(failed.exception))
        self.assertTrue(all(stat.S_IMODE(copy.stat().st_mode) == 0o600 for copy in backup.glob('*/profiles/local.yaml')))
        self.assertFalse(list(overlay.parent.glob('.asvm-listener-*')))

    def test_shared_lock_blocks_vm_and_native_publication(self):
        self.write('config.yaml', {'mixed-port': 7890})
        self.start_patch(patch.object(network.clash, 'offline_validate'))
        self.start_patch(patch.object(network.clash, 'require_verge_closed'))
        before = self.snapshot()
        with network.clash.network_lock(self.root):
            with self.assertRaisesRegex(ActionRequired, '其他修改'):
                network.ensure_first_hop(dict(self.request, maintenance=True))
        self.assertEqual(self.snapshot(), before)

    @contextmanager
    def fake_core(self, scenario):
        observed = {}
        source_ready = threading.Event()

        class Listener(socketserver.BaseRequestHandler):
            def handle(self):
                observed['source'] = self.client_address[1]
                observed['connect'] = self.request.recv(4096)
                self.request.sendall(b'HTTP/1.1 200 Connection established\r\n\r\n')
                source_ready.set()
                self.request.recv(1)

        class Controller(BaseHTTPRequestHandler):
            def do_GET(self):
                if self.headers.get('Authorization') != 'Bearer fixture-auth':
                    self.send_error(401)
                    return
                port = listener.server_address[1]
                values = {
                    '/configs': {'mode': 'rule', 'mixed-port': port},
                    '/rules': {'rules': [{'type': 'IPCIDR', 'payload': f'{LANDING_IP}/32',
                                          'proxy': 'Global Choice' if scenario == 'global' else NODE}]},
                    '/proxies': {'proxies': {NODE: {'type': 'Http'},
                                             'Global Choice': {'type': 'Selector', 'now': NODE, 'all': [NODE, 'DIRECT']}}},
                }
                if self.path == '/connections':
                    source_ready.wait(2)
                    metadata = {'sourceIP': '127.0.0.1', 'sourcePort': str(observed['source']),
                                'destinationIP': LANDING_IP, 'destinationPort': str(LANDING_PORT),
                                'inboundIP': '127.0.0.1', 'inboundPort': str(port),
                                'network': 'tcp', 'type': 'HTTPS'}
                    if scenario == 'old':
                        metadata['sourcePort'] = str(observed['source'] - 1)
                    if scenario == 'wrong-port':
                        metadata['destinationPort'] = '443'
                    record = {'metadata': metadata, 'rule': 'IPCIDR', 'rulePayload': f'{LANDING_IP}/32',
                              'chains': ['DIRECT'] if scenario == 'direct' else [NODE]}
                    values['/connections'] = {'connections': [] if scenario == 'absent' else [record]}
                body = json.dumps(values[self.path]).encode()
                self.send_response(200)
                self.send_header('Content-Length', str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *_args):
                pass

        sock_path = self.home / 'control.sock'
        with socketserver.TCPServer(('127.0.0.1', 0), Listener) as listener, \
                socketserver.UnixStreamServer(str(sock_path), Controller) as controller:
            configured = SUBSCRIPTION['proxies'][:1]
            if scenario == 'stale-profile':
                configured = [dict(configured[0], server='192.0.2.26')]
            self.write('clash-verge.yaml', {'external-controller-unix': str(sock_path), 'secret': 'fixture-auth',
                                            'proxies': configured})
            port = listener.server_address[1]
            self.write('config.yaml', {'mixed-port': port, 'mode': 'rule'})
            self.fixture(rules=[f'IP-CIDR,{LANDING_IP}/32,{NODE},no-resolve', 'MATCH,Global Choice'])
            servers = (listener, controller)
            threads = [threading.Thread(target=server.serve_forever, kwargs={'poll_interval': 0.01}) for server in servers]
            for thread in threads:
                thread.start()
            try:
                yield port, observed
            finally:
                for server in servers:
                    server.shutdown()
                for thread in threads:
                    thread.join(timeout=3)
                sock_path.unlink()

    def test_configured_controller_is_exclusive_for_deployment_and_diagnostics(self):
        from test_suite import isolated_controller
        ctl = (Path(__file__).resolve().parents[1] / 'host/ctl.sh').read_text()
        block = ctl.split('clash_first_hop_status() {', 1)[1].split("\nPY\n}", 1)[0].split("<<'PY'\n", 1)[1]
        default, private = self.home / 'default.sock', self.home / 'private.sock'
        temp = self.home / 'system-temp'
        temp.mkdir(mode=0o700)
        placeholder = temp / 'verge-mihomo.sock'
        other = self.home / 'other'
        other.mkdir(mode=0o700)
        getconf = self.home / 'getconf'
        getconf.write_text(f'#!/bin/sh\n[ "$1" = DARWIN_USER_TEMP_DIR ] || exit 1\necho "{temp}/"\n')
        getconf.chmod(0o700)
        self.assertEqual(block.count('"/usr/bin/getconf"'), 1)
        script = isolated_controller(block, default).replace('"/usr/bin/getconf"', repr(str(getconf)))
        minimal = {'HOME':str(self.home), 'PATH':'/usr/bin:/bin', 'TMPDIR':str(other)}
        calls = []

        class Controller(BaseHTTPRequestHandler):
            def do_GET(self):
                calls.append((self.server.server_address, self.headers.get('Authorization') == 'Bearer fixture-auth'))
                data = {'/configs': {'mode':'rule'},
                        '/rules': {'rules':[dict(type='IPCIDR', payload=f'{LANDING_IP}/32', proxy=NODE)]},
                        '/proxies': {'proxies':{NODE:{'type':'Http'}}}, '/connections': {'connections':[]}}
                self.send_response(200)
                self.end_headers()
                self.wfile.write(json.dumps(data[self.path]).encode())

            def log_message(self, *_args):
                pass

        def serve(path):
            server = socketserver.UnixStreamServer(str(path), Controller)
            self.addCleanup(server.server_close)
            threading.Thread(target=server.serve_forever, args=(0.01,), daemon=True).start()
            self.addCleanup(server.shutdown)

        serve(default)
        serve(private)
        link = self.home / 'link'
        link.symlink_to(default)
        regular = self.home / 'regular'
        regular.touch()
        proxy = SUBSCRIPTION['proxies'][0]
        settings = {'proxies': [proxy], 'secret': 'fixture-auth'}
        key = 'external-controller-unix'
        self.start_patch(patch.object(network_probe, 'DEFAULT_CONTROLLER', str(default)))
        self.start_patch(patch.object(network_probe, 'GETCONF', str(getconf)))
        self.start_patch(patch.dict(os.environ, minimal, clear=True))

        def check(config, expected):
            self.write('clash-verge.yaml', config)
            with self.subTest(expected=expected, stage='deploy'):
                if expected is None:
                    with self.assertRaises(ActionRequired):
                        network_probe.controller_endpoint(self.root, proxy)
                else:
                    path, headers = network_probe.controller_endpoint(self.root, proxy)
                    self.assertEqual(path, expected)
                    calls.clear()
                    network_probe.api_get(path, headers, '/configs')
                    self.assertEqual(calls, [(str(expected), True)])
            with self.subTest(expected=expected, stage='status'):
                calls.clear()
                result = subprocess.run(['/usr/bin/python3', '-I', '-', LANDING_IP, 'records'], input=script,
                                        capture_output=True, text=True, timeout=8, env=minimal)
                self.assertNotIn('fixture-auth', result.stdout + result.stderr)
                self.assertEqual(calls, [(str(expected), True)] * 4 if expected else [])
                self.assertEqual(result.returncode, int(expected is None))
                checks = json.loads(result.stdout.split('\t', 1)[1])
                self.assertEqual(checks['clash_rules']['status'], 'pass' if expected else 'unknown')

        check(settings, default)
        check({**settings, key:str(private)}, private)
        check(f'"{key}": "{private}" # private\nsecret: fixture-auth\nproxies: {json.dumps([proxy])}', private)
        check(f'{key}: {private}\nsecret: fixture-auth\nproxies: {json.dumps([proxy])}\ndns: [https://example.test]', private)
        for value in (str(self.home / 'gone'), str(other / placeholder.name), str(link), str(regular),
                      'relative', str(self.home / '..' / 'x'), None, ''):
            with self.subTest(value=value):
                check({**settings, key:value}, None)
        check('external-controller-unix: [', None)
        service = {**settings, key:str(placeholder)}
        check(service, default)
        temp.chmod(0o755)
        check(service, None)
        temp.chmod(0o700)
        getconf.unlink()
        check(service, None)
        placeholder.symlink_to(default)
        check(service, None)
        placeholder.unlink()
        serve(placeholder)
        check(service, placeholder)

    def test_live_probe_binds_connection_evidence_to_listener_source_and_landing_port(self):
        with self.fake_core('good') as (port, observed):
            plan = network.preview(self.request)
            with self.assertRaisesRegex(ActionRequired, '首跳节点自确认后'):
                network.ensure_first_hop(self.request, expected_first_hop_sha256='0' * 64)
            self.assertEqual(observed, {})
            self.assertEqual(network.ensure_first_hop(self.request, expected_fingerprint=plan['fingerprint'],
                                                      expected_first_hop_sha256=plan['first_hop_sha256']), port)
            self.assertTrue(observed['connect'].startswith(f'CONNECT {LANDING_IP}:{LANDING_PORT} '.encode()))
            self.assertNotIn(b'secret', observed['connect'])
        with patch.object(network_probe, 'VERIFY_SECONDS', 0.23):
            for scenario in ('global', 'old', 'wrong-port', 'direct', 'absent', 'stale-profile'):
                with self.subTest(scenario=scenario), self.fake_core(scenario) as (_, observed):
                    with self.assertRaises(ActionRequired) as failed:
                        network.ensure_first_hop(self.request)
                    self.assertNotIn('fixture-auth', str(failed.exception))
                    if scenario in ('global', 'stale-profile'):
                        self.assertEqual(observed, {})

    @unittest.skipUnless(os.environ.get('ASVM_TEST_MIHOMO'), 'optional isolated Mihomo binary')
    def test_real_udp_handshakes_reach_socks_first_hop(self):
        core = Path(os.environ['ASVM_TEST_MIHOMO']).resolve()
        self.start_patch(patch.object(network.clash, 'installed_mihomo', return_value=core))
        policy = '(version 1) (allow default) (deny network-outbound) (allow network-outbound (remote ip "localhost:*"))'
        launch = subprocess.Popen

        def restricted(args, **kwargs):
            if args[0] == core:
                args = ['/usr/bin/sandbox-exec', '-p', policy, *args]
            return launch(args, **kwargs)

        self.start_patch(patch.object(subprocess, 'Popen', restricted))
        wg = {'type': 'wireguard', 'private-key': b64encode(bytes(range(32))).decode(), 'ip': '10.0.0.2',
              'public-key': b64encode(bytes(range(1, 33))).decode()}
        for settings in (wg, {'type':'hysteria2', 'password':'demo', 'sni':'gateway.example'}):
            with self.subTest(protocol=settings['type']), socket.socket() as server, \
                    socket.socket(type=socket.SOCK_DGRAM) as relay:
                for sock in (server, relay):
                    sock.bind(('127.0.0.1', 0))
                    sock.settimeout(4)
                server.listen()
                first = dict(type='socks5', name='first', server='127.0.0.1', port=server.getsockname()[1], udp=True)
                outbound = dict(settings, name='exit', server=LANDING_IP, port=443, **{'dialer-proxy':'first'})
                with egress.probe_proxy([first, outbound]) as (port, auth), \
                        socket.create_connection(('127.0.0.1', port), timeout=3) as client:
                    client.sendall(b'CONNECT 192.0.2.2:443 HTTP/1.1\r\nHost: 192.0.2.2:443\r\nProxy-Authorization: Basic '
                                   + b64encode(auth.encode()) + b'\r\n\r\n')
                    upstream, _ = server.accept()
                    with upstream:
                        upstream.settimeout(3)
                        self.assertEqual(upstream.recv(3, socket.MSG_WAITALL), bytes([5, 1, 0]))
                        upstream.sendall(bytes([5, 0]))
                        self.assertEqual(upstream.recv(10, socket.MSG_WAITALL)[:3], bytes([5, 3, 0]))
                        upstream.sendall(bytes([5, 0, 0, 1, 127, 0, 0, 1]) + relay.getsockname()[1].to_bytes(2, 'big'))
                        datagram = relay.recv(4096)
                        self.assertEqual(datagram[:10], bytes([0, 0, 0, 1]) + socket.inet_aton(LANDING_IP)
                                         + (443).to_bytes(2, 'big'))
                        self.assertGreater(len(datagram), 10)

    @unittest.skipUnless(os.environ.get('ASVM_TEST_MIHOMO'), 'optional isolated Mihomo binary')
    def test_real_core_offline_validation_and_outbound_connect(self):
        core = Path(os.environ['ASVM_TEST_MIHOMO']).resolve()
        control = self.home / 'real-control.sock'
        with socket.socket() as reserve:
            reserve.bind(('127.0.0.1', 0))
            port = reserve.getsockname()[1]
        requests = []
        reached_landing = threading.Event()

        class Landing(socketserver.BaseRequestHandler):
            def handle(self):
                reached_landing.set()
                self.request.recv(1)

        class Upstream(socketserver.BaseRequestHandler):
            def handle(self):
                request = self.request.recv(4096).splitlines()[0]
                requests.append(request)
                if request != f'CONNECT {LANDING_IP}:{landing_port} HTTP/1.1'.encode():
                    self.request.sendall(b'HTTP/1.1 502 Bad Gateway\r\n\r\n')
                    return
                with socket.create_connection(('127.0.0.1', landing_port), timeout=2):
                    self.request.sendall(b'HTTP/1.1 200 Connection established\r\n\r\n')
                    self.request.recv(1)

        with socketserver.TCPServer(('127.0.0.1', 0), Landing) as landing, \
                socketserver.TCPServer(('127.0.0.1', 0), Upstream) as upstream:
            landing_port = landing.server_address[1]
            for server in (landing, upstream):
                worker = threading.Thread(target=server.serve_forever, kwargs={'poll_interval': 0.01}, daemon=True)
                worker.start()
                self.addCleanup(worker.join, 3)
                self.addCleanup(server.shutdown)
            settings = {'mode': 'rule', 'mixed-port': port, 'external-controller-unix': str(control),
                        'allow-lan': False, 'geo-auto-update': False, 'find-process-mode': 'off'}
            self.write('config.yaml', settings)
            self.write('clash-verge.yaml', settings)
            self.fixture(proxies=[{'name': NODE, 'type': 'http', 'server': '127.0.0.1',
                                   'port': upstream.server_address[1]}])
            self.start_patch(patch.object(network.clash, 'installed_mihomo', return_value=core))
            self.start_patch(patch.object(network.clash, 'require_verge_closed'))
            request = dict(self.request, maintenance=True, landing=dict(self.request['landing'], port=landing_port))
            self.assertTrue(network.preview(request)['requires_maintenance'])
            with self.assertRaisesRegex(ActionRequired, '已备份并写入'):
                network.ensure_first_hop(request)
            candidate = settings | network.helper('host-options', b'', self.root)['candidate']
            config = self.home / 'runtime.yaml'
            config.write_text(json.dumps(candidate))
            self.write('clash-verge.yaml', candidate)
            policy = '(version 1) (allow default) (deny network-outbound) (allow network-outbound (remote ip "localhost:*"))'
            with (self.home / 'core-test.log').open('w+') as report:
                process = subprocess.Popen(['/usr/bin/sandbox-exec', '-p', policy, str(core), '-d', str(self.home), '-f', str(config)],
                                           env={'HOME': str(self.home)}, stdout=report, stderr=report)
                try:
                    for _ in range(100):
                        if control.exists() or process.poll() is not None:
                            break
                        time.sleep(0.03)
                    report.seek(0)
                    self.assertTrue(control.exists(), report.read())
                    self.assertEqual(network.ensure_first_hop(request), port)
                    self.assertTrue(reached_landing.wait(2))
                    self.assertEqual(requests, [f'CONNECT {LANDING_IP}:{landing_port} HTTP/1.1'.encode()])
                    wrong_port = 18443 if landing_port != 18443 else 18444
                    with patch.object(network_probe, 'VERIFY_SECONDS', 0.45), self.assertRaises(ActionRequired):
                        network.ensure_first_hop(dict(request, landing=dict(request['landing'], port=wrong_port)))
                finally:
                    process.terminate()
                    process.wait(timeout=5)

    def test_ctl_uses_landing_ip_and_old_env_falls_back_to_egress_ip(self):
        ctl = Path(__file__).resolve().parents[1] / 'host/ctl.sh'
        script = ctl.read_text().split('\nlabel=', 1)[0] + '\nprintf "%s\\n" "$vds_ip"\n'
        script_path = self.home / 'ctl-fixture.sh'
        script_path.write_text(script)
        env = ('ENV_NAME=fixture\nLIMA_BIN=/bin/false\nLIMA_HOME=/unused\nLIMA_INSTANCE=fixture\n'
               'SSH_HOST=fixture\nGUEST_USER=fixture\nGUEST_UID=1000\n'
               'HOST_PROXY_PORT=7890\nVM_TUNNEL_PORT=7080\nEGRESS_IP=198.51.100.92\nEGRESS_TZ=UTC\n')
        env_path = self.home / 'env.sh'
        base_env = {line.split('=', 1)[0]: line.split('=', 1)[1] for line in env.splitlines()}
        for given, expected in (('', '198.51.100.92'), (f'LANDING_IP={LANDING_IP}\n', LANDING_IP)):
            env_path.write_text(env + given)
            output = subprocess.check_output(['/bin/sh', str(script_path), 'status'], text=True,
                                             env={**os.environ, **base_env, 'LANDING_IP': '198.51.100.100'})
            self.assertEqual(output.strip(), expected)


if __name__ == '__main__':
    unittest.main()
