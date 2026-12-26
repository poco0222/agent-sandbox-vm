"""Exercise the v1.0.0 host entry through offline maintenance in a synthetic HOME."""
from hashlib import sha256
import json
from pathlib import Path
import shlex
import subprocess
import unittest
from unittest.mock import patch

from test_host_environments import HostCase
import test_local_web
from host_fixture import snapshot
from native import environments, install, runtime
from vmsetup import engine, hosts, release


class ReleaseCompatibilityTests(unittest.TestCase):
    def test_v1_updater_accepts_current_file_set(self):
        # v1.0.0 compares the archive names with FILES by exact set equality.
        digest = sha256('\n'.join(sorted(release.FILES)).encode()).hexdigest()
        self.assertEqual(digest, 'f26087f5d08aa10c2f46fa85107660f5c2c50a2d8862e6f294fffeb2c17e7c32')


class HostUpgradeTests(HostCase):
    def setUp(self):
        super().setUp()
        self.original()
        mac = self.mac
        mac.write(mac.home / '.dedicated/account', 'ny')
        for name, port in [('alpha', 21100), ('beta', 21200)]:
            marker = dict(host_port=port, ports=dict(SSH_LOCAL_PORT=port + 1, BROWSER_VNC_PORT=port + 2))
            mac.write(mac.repo / 'envs' / name / '.asvm-owner.json', json.dumps(marker))
            mac.write(engine._directory(name, create=True) / 'status.json', json.dumps(dict(env=name)))
            self.add_listener(port)
        self.effective()
        self.assertTrue({21100, 21200} <= hosts.reserved())
        mac.write(mac.bin / 'claude', '#!/bin/sh\nexec "$TEST_PYTHON" -I -B -c '
                  + shlex.quote('import os,json; print(json.dumps(dict(os.environ)))') + '\n', 0o700)
        self.pin_fixture()

    def install_old(self, external):
        # Reverse only the TARGETS delta. Check against the tag before publishing,
        # without embedding the old module or needing a checkout at test time.
        source = Path(runtime.__file__).read_text()
        old = source.replace("            ('IP-CIDR', ipaddress.ip_network('153.61.224.0/22')),\n", '')
        old = old.replace("104.0/21')),\n            ('IP-CIDR6'", "104.0/21')), ('IP-CIDR6'")
        self.assertEqual(sha256(old.encode()).hexdigest(),
                         '025bcaeb492b720863e56699e55af9f935d274b0f0ff217b64a8d3e3980a055d')
        historical = self.mac.repo / 'v1'
        self.mac.write(historical / 'runtime.py', old)
        self.mac.write(historical / 'links.py', (install.SOURCE / 'links.py').read_text())
        with patch.object(install, 'SOURCE', historical):
            if external:
                fixture = test_local_web.LocalTests
                body = fixture.existing(self)
                plan = fixture.measure_existing(self, body)
                self.assertEqual(fixture.confirm_existing(self, plan)['state'], 'complete')
                host = environments.managed(self.mac.home, 'work')
            else:
                host = self.deploy('work')
            self.assertEqual(host.verify_release()[1], old.encode())
            self.assertEqual(bool(host.external()), external)
            return host

    def check_upgrade(self, external):
        host = self.install_old(external)
        home = self.mac.home
        _, account, _, port, expected, _ = host.data()
        self.mac.write(account / 'account', 'work')
        tools = install.installed_tools(home)
        self.assertFalse(hosts.current_entry(host))
        old_settings, _, old_links = host.verify_release()
        new, _, current, _ = install.release_path(host.state, host.entry, host.config, tools, 'work', host.external())
        self.assertFalse(new.exists())
        body = dict(kind='host', name='work', remove=False)
        before = snapshot(home)
        instances = snapshot(self.mac.repo / 'envs')
        calls = self.mac.calls()
        handler = self.handler.return_value
        with patch.object(runtime, 'live_network', side_effect=AssertionError('offline maintenance')), \
                patch.object(runtime, 'check_proxy', side_effect=AssertionError('offline maintenance')):
            preview = self.post('maintenance/preview', body)
            self.assertEqual(preview['changes'], ['更新专用运行脚本和工具路径'])
            self.assertEqual(snapshot(home), before)
            self.post('maintenance/apply', dict(ticket=preview['ticket'], confirmed=True))
            self.assertEqual(self.post('maintenance/preview', body)['changes'], [])
        self.assertEqual(self.mac.calls(), calls)
        self.assertEqual(self.handler.return_value, handler)
        self.assertTrue(hosts.current_entry(host))
        self.assertEqual(host.verify_release(), [old_settings, current, old_links])
        self.assertIn(b'153.61.224.0/22', current)
        self.assertEqual(snapshot(self.mac.repo / 'envs'), instances)
        # Only the Work entry and new release may change. Include directory mtimes
        # except for the two parents receiving the atomic writes.
        allowed = {str(p.relative_to(home)) for p in (host.entry, host.entry.parent, new.parent)}

        def protected(tree):
            return {k: v for k, v in tree.items()
                    if k not in allowed and not (home / k).is_relative_to(new)}

        self.assertEqual(protected(snapshot(home)), protected(before))
        env = dict(self.mac.env, PROXY_URL=runtime.proxy_url(port), EXIT_IP=str(expected),
                   CLAUDE_CONFIG_DIR=str(home / '.dedicated'), ANTHROPIC_API_KEY='fake',
                   CLAUDE_CODE_OAUTH_TOKEN='fake', ALL_PROXY='bogus', HTTPS_PROXY='bogus')

        def launch():
            return subprocess.run([host.launcher, 'hello'], env=env, capture_output=True, text=True, timeout=10)

        rules = self.network['rules']
        self.network['rules'] = [rule for rule in rules if '153.61.224.0/22' not in rule]
        self.effective()
        self.assertNotEqual(launch().returncode, 0)
        self.network['rules'] = rules
        self.effective()
        result = launch()
        self.assertEqual(result.returncode, 0, result.stderr)
        actual = json.loads(result.stdout)
        self.assertEqual(actual['CLAUDE_CONFIG_DIR'], str(account))
        self.assertEqual(actual['HTTPS_PROXY'], runtime.proxy_url(port))
        self.assertFalse({'ANTHROPIC_API_KEY', 'CLAUDE_CODE_OAUTH_TOKEN', 'ALL_PROXY'} & actual.keys())

    def test_managed_listener(self):
        self.check_upgrade(False)

    def test_external_listener(self):
        self.check_upgrade(True)
