import errno
import json
import os
from pathlib import Path
import shutil
import stat
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import network_setup as network


RUBY = shutil.which('ruby')
SUBSCRIPTION = '''# Original subscription
proxy-groups:
  - name: "选择组"
    type: select
    proxies: [DIRECT]
rules: ['MATCH,DIRECT']
dns:
  nameserver: [https://example.invalid/dns-query]
'''
REGISTRY = '''# Registry notes
current: first
items:
  - uid: first
    type: remote
    file: first.yaml
    option:
      update_interval: 120 # keep this
      merge: shared
  - uid: second
    type: local
    file: second.yaml
    option: {merge: shared}
  - uid: shared
    type: merge
    file: shared.yaml
'''
OVERLAY = '''# Existing override
dns:
  nameserver: [https://example.invalid/dns-query] # keep formatting
listeners:
- name: other
  type: http
  listen: 127.0.0.1
  port: 28601
  proxy: DIRECT
'''


@unittest.skipUnless(RUBY and Path(network.SANDBOX).exists(), 'requires Ruby and macOS sandbox-exec')
class NetworkSetupTest(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix='asvm-test-network-')
        self.addCleanup(temporary.cleanup)
        self.home = Path(temporary.name).resolve()
        self.root = self.home / 'clash'
        self.backup = self.home / 'backup'
        self.mihomo = self.home / 'fake-mihomo'
        self.root.mkdir()
        (self.root / 'profiles').mkdir()
        self.write('profiles.yaml', REGISTRY)
        self.write('profiles/first.yaml', SUBSCRIPTION)
        self.write('profiles/shared.yaml', OVERLAY.split('listeners:')[0] + 'listeners: []\n')
        self.write('config.yaml', 'mixed-port: 28602\nmode: rule\n')
        self.mihomo.write_text('''#!/usr/bin/ruby
require 'yaml'
abort unless ARGV[0] == '-t' && ARGV[1] == '-d' && ARGV[3] == '-f'
abort unless ENV['HOME'] == ARGV[2] && Dir.pwd == ARGV[2] && ARGV[4] == File.join(ARGV[2], 'candidate.yaml')
config = YAML.safe_load(File.read(ARGV[4]))
listener = config.fetch('listeners').first
abort unless listener.values_at('type', 'listen', 'port', 'proxy') == ['mixed', '127.0.0.1', 28600, '选择组']
abort unless config['mixed-port'] == 28602 && config['mode'] == 'rule'
abort unless config['dns']['nameserver'] == ['https://example.invalid/dns-query']
''', encoding='utf-8')
        self.mihomo.chmod(0o700)
        self.mock(patch.dict(os.environ, {'HOME': str(self.home)}))
        self.mock(patch.object(network, 'check_port'))
        self.mock(patch.object(network, 'require_verge_closed'))

    def mock(self, manager):
        self.addCleanup(manager.stop)
        return manager.start()

    def write(self, relative, content):
        (self.root / relative).write_text(content, encoding='utf-8')

    def preview(self, group='选择组', port=28600):
        return network.preview_network(self.root, port, group, ruby=RUBY, mihomo=self.mihomo)

    def apply(self, plan):
        return network.apply_network(plan, self.backup, maintenance_confirmed=True)

    def capture(self):
        return {str(path.relative_to(self.root)): path.read_bytes() for path in self.root.rglob('*') if path.is_file()}

    def private_merge(self):
        self.write('profiles/shared.yaml', OVERLAY)
        self.write('profiles.yaml', REGISTRY.replace('option: {merge: shared}', 'option: {}'))

    def test_shared_merge_backup_and_idempotency(self):
        original = self.capture()
        plan = self.preview()
        self.assertTrue(plan.changed)
        self.assertTrue(plan.requires_relaunch)
        self.assertEqual(original, self.capture())
        with self.assertRaisesRegex(network.SetupError, '维护窗口'):
            network.apply_network(plan, self.backup)
        self.assertFalse(self.backup.exists())

        result = self.apply(plan)
        registry = (self.root / 'profiles.yaml').read_text()
        self.assertIn('update_interval: 120 # keep this', registry)
        self.assertIn('option: {merge: shared}', registry)
        overlay = self.root / next(path for path, _ in plan.changes if path != 'profiles.yaml')
        self.assertIn(OVERLAY.split('listeners:')[0], overlay.read_text())
        after = self.capture()
        self.assertEqual({key: after[key] for key in original if key != 'profiles.yaml'},
                         {key: original[key] for key in original if key != 'profiles.yaml'})
        self.assertEqual(result.backup.joinpath('profiles.yaml').read_bytes(), original['profiles.yaml'])
        manifest = json.loads(result.backup.joinpath('manifest.json').read_bytes())['files']
        self.assertEqual(manifest['profiles.yaml']['before'], network.digest(original['profiles.yaml']))
        self.assertEqual(manifest['profiles.yaml']['after'], network.digest(after['profiles.yaml']))
        self.assertEqual(stat.S_IMODE(result.backup.stat().st_mode), 0o700)
        self.assertEqual(stat.S_IMODE(result.backup.joinpath('profiles.yaml').stat().st_mode), 0o600)

        no_change = self.preview()
        self.assertFalse(no_change.changed)
        self.assertFalse(self.apply(no_change).changed)
        self.assertEqual(after, self.capture())
        self.assertEqual(len(list(self.backup.glob('clash-listener-*'))), 1)

    def test_private_merge_does_not_edit_registry_or_require_exit(self):
        self.private_merge()
        original = self.capture()
        (self.root / 'profiles/shared.yaml').chmod(0o640)
        plan = self.preview()
        self.assertFalse(plan.requires_relaunch)
        self.apply(plan)
        network.require_verge_closed.assert_not_called()
        self.assertEqual((self.root / 'profiles.yaml').read_bytes(), original['profiles.yaml'])
        self.assertIn('port: 28601', (self.root / 'profiles/shared.yaml').read_text())
        self.assertEqual(stat.S_IMODE((self.root / 'profiles/shared.yaml').stat().st_mode), 0o640)

    def test_legacy_lock_and_atomic_replacement_preserve_other_writers(self):
        self.private_merge()
        plan = self.preview()
        lock = self.root / '.claude-env.lock'
        lock.mkdir()
        with self.assertRaisesRegex(network.SetupError, '其他操作'):
            self.apply(plan)
        self.assertTrue(lock.is_dir())
        lock.rmdir()

        target = self.root / 'profiles/shared.yaml'
        swap = network.swap_paths

        def write_first(left, right):
            if target.read_text() == OVERLAY:
                target.write_text(OVERLAY + '# latest edit\n')
            swap(left, right)

        with patch.object(network, 'swap_paths', side_effect=write_first):
            with self.assertRaisesRegex(network.SetupError, '写入时被修改'):
                self.apply(plan)
        self.assertEqual(target.read_text(), OVERLAY + '# latest edit\n')

    def test_inherited_listeners_are_not_frozen_into_a_private_overlay(self):
        self.write('profiles/shared.yaml', OVERLAY)
        with self.assertRaisesRegex(network.SetupError, '共享扩展'):
            self.preview()
        self.write('profiles/shared.yaml', OVERLAY.replace('proxy: DIRECT', 'proxy: 选择组'))
        self.assertFalse(self.preview(port=28601).changed)
        self.write('profiles.yaml', REGISTRY.replace('merge: shared', 'merge: Merge').replace('uid: shared', 'uid: Merge'))
        original = (self.root / 'profiles/shared.yaml').read_bytes()
        with self.assertRaisesRegex(network.SetupError, '原来源手动添加'):
            self.preview()
        self.assertEqual((self.root / 'profiles/shared.yaml').read_bytes(), original)
        self.assertFalse(self.backup.exists())

    def test_group_missing_port_conflict_and_invalid_syntax_never_write(self):
        self.private_merge()
        original = self.capture()
        with self.assertRaisesRegex(network.SetupError, '指定代理组'):
            self.preview(group='missing')
        for port in (28601, 28602):
            with self.assertRaisesRegex(network.SetupError, '冲突'):
                self.preview(port=port)
        with patch.object(network, 'offline_validate', side_effect=network.SetupError('离线校验失败')):
            with self.assertRaisesRegex(network.SetupError, '离线校验失败'):
                self.preview()
        self.assertEqual(original, self.capture())
        self.assertFalse(self.backup.exists())

    def test_apply_refuses_preview_drift_and_unsafe_provider_path(self):
        plan = self.preview()
        self.write('profiles/first.yaml', SUBSCRIPTION + '# refreshed\n')
        latest = self.capture()
        with self.assertRaisesRegex(network.SetupError, '预览后发生变化'):
            self.apply(plan)
        self.assertEqual(latest, self.capture())
        self.assertFalse(self.backup.exists())
        self.write('profiles/first.yaml', SUBSCRIPTION + 'proxy-providers: {p: {path: ../outside}}\n')
        with self.assertRaisesRegex(network.SetupError, '缓存路径'):
            self.preview()

    def test_nested_provider_caches_reach_offline_validation(self):
        self.write('profiles/first.yaml', SUBSCRIPTION + '''rule-providers:
  reject: {path: ./ruleset/reject.yaml}
proxy-providers:
  p: {path: providers/nested/proxy.yaml}
''')
        for path in ('ruleset/reject.yaml', 'providers/nested/proxy.yaml'):
            (self.root / path).parent.mkdir(parents=True)
            self.write(path, 'payload: []\n')
        with self.mihomo.open('a', encoding='utf-8') as script:
            script.write('''%w[ruleset/reject.yaml providers/nested/proxy.yaml].each do |name|
  abort unless File.read(name) == "payload: []\\n" && File.stat(name).mode & 0777 == 0600
end
''')
        self.assertTrue(self.preview().changed)

    def test_provider_caches_reject_escaped_paths_symlinks_and_nonfiles(self):
        cached = self.root / 'ruleset'
        cached.mkdir()
        outside = self.home / 'outside'
        outside.mkdir()
        (outside / 'cache.yaml').write_text('payload: []\n')
        (self.root / 'redirect').symlink_to(outside, target_is_directory=True)
        self.write('not-a-directory', 'payload: []\n')
        (cached / 'link.yaml').symlink_to(outside / 'cache.yaml')
        (cached / 'directory.yaml').mkdir()
        os.mkfifo(cached / 'pipe.yaml')
        os.link(outside / 'cache.yaml', cached / 'hardlink.yaml')
        for path, message in (
            ('ruleset/../cache.yaml', '缓存路径'),
            (str(outside / 'cache.yaml'), '缓存路径'),
            ('redirect/cache.yaml', '路径类型'),
            ('not-a-directory/cache.yaml', '路径类型'),
            ('ruleset/link.yaml', '路径类型'),
            ('ruleset/directory.yaml', '路径类型'),
            ('ruleset/pipe.yaml', '路径类型'),
            ('ruleset/hardlink.yaml', '路径类型'),
        ):
            with self.subTest(path=path):
                self.write('profiles/first.yaml', SUBSCRIPTION +
                           f'proxy-providers: {{p: {{path: {json.dumps(path)}}}}}\n')
                with self.assertRaisesRegex(network.SetupError, message):
                    self.preview()

    def test_failed_registry_publish_rolls_back_only_unchanged_files(self):
        plan = self.preview()
        original = self.capture()
        publish = network.publish

        def fail_registry(path, *args):
            if path.name == 'profiles.yaml':
                raise OSError(errno.EACCES, 'synthetic failure')
            return publish(path, *args)

        with patch.object(network, 'publish', side_effect=fail_registry):
            with self.assertRaisesRegex(network.SetupError, '备份'):
                self.apply(plan)
        self.assertEqual(original, self.capture())

        new_merge = self.root / plan.changes[0][0]

        def user_edits_while_publishing(path, *args):
            if path.name == 'profiles.yaml':
                new_merge.write_text('# new user change\n')
                raise OSError(errno.EACCES, 'synthetic failure')
            return publish(path, *args)

        with patch.object(network, 'publish', side_effect=user_edits_while_publishing):
            with self.assertRaisesRegex(network.SetupError, '保留现场'):
                self.apply(plan)
        self.assertEqual(new_merge.read_text(), '# new user change\n')
        self.assertEqual((self.root / 'profiles.yaml').read_bytes(), original['profiles.yaml'])

    def test_cli_json_preview_and_expected_digest(self):
        self.private_merge()
        args = [sys.executable, '-I', '-B', str(network.SOURCE / 'network_setup.py'),
                '--clash-dir', str(self.root), '--backup-dir', str(self.backup), '--mihomo', str(self.mihomo),
                '--ruby', RUBY, '--port', '28600', '--group', '选择组', '--json']
        # Run the entry point with both host probes replaced before loading the CLI.
        harness = '''
import pathlib, subprocess, sys
sys.path.insert(0, str(pathlib.Path(sys.argv.pop(1)).parent))
import network_setup
run = subprocess.run
def isolated_run(args, **kwargs):
    if args[0] not in ('/usr/bin/ruby', '/usr/bin/sandbox-exec'):
        raise AssertionError('unexpected subprocess')
    return run(args, **kwargs)
network_setup.subprocess.run = isolated_run
network_setup.check_port = lambda port: None
network_setup.require_verge_closed = lambda: None
raise SystemExit(network_setup.main())
'''
        cli = args[:3] + ['-c', harness] + args[3:]
        preview = json.loads(subprocess.check_output(cli))
        self.assertTrue(preview['changed'])
        self.write('profiles/first.yaml', SUBSCRIPTION + '# updated after preview\n')
        stale = subprocess.run(cli + ['--apply', '--expect', preview['preview_digest']], capture_output=True, text=True)
        self.assertNotEqual(stale.returncode, 0)
        self.assertIn('配置已有变化', stale.stderr)
        self.assertFalse(self.backup.exists())
        preview = json.loads(subprocess.check_output(cli))
        result = json.loads(subprocess.check_output(cli + ['--apply', '--expect', preview['preview_digest']]))
        self.assertTrue(result['changed'])
        self.assertTrue(Path(result['backup']).is_dir())
        self.assertIn('已写入磁盘', result['summary'])


if __name__ == '__main__':
    unittest.main()
