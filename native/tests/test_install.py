"""Run the public entry point from a temporary source tree with fake host services."""

from contextlib import redirect_stdout
from io import StringIO
import json
import os
from pathlib import Path
import plistlib
import pty
import select
import shutil
import sqlite3
import stat
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

SOURCE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SOURCE))
import runtime


FAKE_TOOL = '''
import json, os, pathlib, subprocess, sys
name, *args = sys.argv[1:]
name = pathlib.Path(name).name
with open(os.environ['TOOL_LOG'], 'a') as log:
    log.write(json.dumps([name, args, os.environ.get('HTTPS_PROXY'), os.environ.get('ALL_PROXY')]) + '\\n')
if name == 'ps':
    print(os.environ.get('PROCESS_ROWS', ''))
    sys.exit(0)
if name == 'osascript':
    assert args[:3] == ['-l', 'JavaScript', '-e']
    print(json.dumps(dict(languages=['fr-CA'], locale='fr_CA',
                          handler='/example/Test Handler.app', bundle='example.test')))
    sys.exit(0)
if name == 'nc':
    assert args[:4] == ['-z', '-w', '2', '127.0.0.1'] and len(args) == 5
    sys.exit(int(os.environ.get('NC_FAIL', '0')))
if name == 'curl':
    assert args[:5] == ['-q', '--noproxy', '', '--proxy', os.environ['PROXY_URL']]
    assert args[-1] == 'https://api.ipify.org'
    print(os.environ.get('EXIT_IP', '203.0.113.8'))
    sys.exit(0)
if name == 'lsregister':
    assert len(args) == 2 and args[0] == '-f'
    sys.exit(int(os.environ.get('REGISTER_FAIL', '0')))
if name == 'open':
    if args[:2] == ['-n', '-g']:
        assert args[2] == '-W' and args[4:] == ['--args', '--register-only']
        if os.environ.get('ACTIVATE_FAIL'):
            sys.exit(1)
        executable = pathlib.Path(args[3]) / 'Contents/MacOS/launch'
        sys.exit(subprocess.run([executable, *args[5:]]).returncode)
    assert args[:2] == ['-n', '-a'] and args[3] == '--args'
    sys.exit(0)
if name == 'claude':
    sys.exit(int(os.environ.get('CLI_STATUS', '0')))
sys.exit('unexpected command')
'''

FAKE_NETWORK = '''
import argparse, json, os
from pathlib import Path
parser = argparse.ArgumentParser()
for field in ('port', 'group', 'mihomo', 'clash-dir', 'backup-dir', 'ruby'):
    parser.add_argument('--' + field, required=True)
parser.add_argument('--json', action='store_true')
parser.add_argument('--apply', action='store_true')
parser.add_argument('--expect')
args = parser.parse_args()
assert args.json and args.port == '17898' and args.group == "Normal ; $()"
assert args.expect == ('fixture-preview' if args.apply else None)
assert Path(args.mihomo).is_file() and Path(args.clash_dir).is_relative_to(Path.home())
assert Path(args.backup_dir).is_relative_to(Path.home() / 'DevTools/state/claude-env-kit')
with open(os.environ['TOOL_LOG'], 'a') as log:
    log.write(json.dumps(['network-apply' if args.apply else 'network-plan', []]) + '\\n')
print(json.dumps(dict(changed=True, summary='fixture listener change', requires_relaunch=True,
                      preview_digest='fixture-preview')))
'''


def snapshot(root):
    return {str(path.relative_to(root)): (stat.S_IMODE(path.stat().st_mode), path.stat().st_mtime_ns,
                                          path.read_bytes() if path.is_file() else None)
            for path in root.rglob('*')}


class InstallTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory(prefix="local '$ tests ")
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name).resolve()
        self.home, self.bin, self.repo, self.tmp = [self.root / name for name in ('home', 'bin', 'repo', 'tmp')]
        for path in (self.home, self.bin, self.repo / 'native', self.tmp):
            path.mkdir(parents=True)
        shutil.copy2(SOURCE.parent / 'setup', self.repo)
        for name in ('install.py', 'runtime.py', 'dependencies.py'):
            shutil.copy2(SOURCE / name, self.repo / 'native')
        self.write(self.repo / 'native/network_setup.py', FAKE_NETWORK)
        self.write(self.root / 'mock.py', FAKE_TOOL)
        self.log = self.root / 'calls.jsonl'
        self.entry = self.home / 'DevTools/tools/claude-env-kit/bin/claude-env'
        self.app = self.home / 'Applications/Claude Chrome.app'
        self.launch = self.app / 'Contents/MacOS/launch'
        self.state = self.home / 'DevTools/state/claude-env-kit'
        self.config = self.home / '.config/claude-env-kit/config.env'
        self.effective = self.home / runtime.CLASH_DIR / 'clash-verge.yaml'
        self.chrome = self.home / 'Applications/Google Chrome.app'
        self.write(self.chrome / 'Contents/MacOS/Google Chrome', 'fixture', 0o700)
        self.write(self.home / 'Applications/Clash Verge.app/Contents/MacOS/verge-mihomo', 'fixture', 0o700)
        for name in ('ps', 'nc', 'curl', 'lsregister', 'open', 'claude', 'osascript', 'sudo', 'launchctl', 'security'):
            self.write(self.bin / name, '#!/bin/sh\nexec "$TEST_PYTHON" -I -B "$TEST_TOOL" "$0" "$@"\n', 0o700)
        self.env = {'HOME': str(self.home), 'PATH': f'{self.bin}:/usr/bin:/bin', 'TMPDIR': str(self.tmp),
                    'TEST_PYTHON': sys.executable, 'TEST_TOOL': str(self.root / 'mock.py'), 'TOOL_LOG': str(self.log),
                    'ASVM_APPLICATIONS_DIR': str(self.root / 'system apps'), 'PROXY_URL': 'http://127.0.0.1:17898'}

    def write(self, path, content, mode=0o600):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content)
        path.chmod(mode)

    def config_and_listener(self, config=None, port=17898):
        self.write(config or self.config, f'LOCAL_PROXY_PORT={port}\nEXPECTED_EXIT_IP=203.0.113.8\n')
        self.listener(port)

    def listener(self, port=17898):
        self.write(self.effective, f'mixed-port: 7897\nlisteners:\n'
                   f'  - {{name: 专用代理, listen: 127.0.0.1, type: mixed, port: {port}}}\n')

    def run_command(self, *command, **extra):
        return subprocess.run(command, cwd=self.repo, env={**self.env, **extra}, stdin=subprocess.DEVNULL,
                              capture_output=True, text=True, timeout=30)

    def setup(self, *args, **extra):
        return self.run_command(self.repo / 'setup', 'local', *args, **extra)

    def calls(self):
        return [json.loads(line) for line in self.log.read_text().splitlines()] if self.log.exists() else []

    def assertSuccess(self, result):
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_preview_missing_or_existing_keeps_zero_persistent_writes(self):
        (self.bin / 'claude').unlink()
        before = snapshot(self.root)
        result = self.setup('--dry-run')
        self.assertSuccess(result)
        self.assertIn('缺少本机配置', result.stdout)
        self.assertIn('缺少 Claude Code', result.stdout)
        self.assertEqual(snapshot(self.root), before)
        self.assertNotEqual(self.setup().returncode, 0)
        self.assertEqual(snapshot(self.root), before)
        self.config_and_listener()
        before = snapshot(self.root)
        self.assertSuccess(self.setup('--dry-run'))
        self.assertEqual(snapshot(self.root), before)

    def test_adopts_legacy_app_and_explicit_config_without_mutating_user_data(self):
        old_config = self.root / "old kit '$(touch unsafe)'" / 'config.local.env'
        self.config_and_listener(old_config)
        self.write(old_config, old_config.read_text() + "CHROME_DATA_DIR='$HOME/Profiles/专用 A'\n"
                   "CHROME_APP_DIR='$HOME/Desktop/Apps Test'\n"
                   "RES_PROXY_PASS='$(touch unsafe)'\n")
        profile = self.home / 'Profiles/专用 A'
        self.app = self.home / 'Desktop/Apps Test/Claude Chrome.app'
        self.launch = self.app / 'Contents/MacOS/launch'
        self.write(profile / 'Default/Preferences', '{"existing": true}')
        self.write(profile / 'Default/session.data', 'synthetic session')
        cookie_db = profile / 'Default/Network/Cookies'
        cookie_db.parent.mkdir()
        db = sqlite3.connect(cookie_db)
        try:
            db.execute('CREATE TABLE cookies (host_key, name, value)')
            db.execute('INSERT INTO cookies VALUES (?, ?, ?)', ('example.invalid', 'session', 'fixture'))
            db.commit()
        finally:
            db.close()
        self.write(self.home / '.claude/settings.json', 'synthetic existing settings')
        self.write(self.launch, 'legacy launcher', 0o755)
        (self.app / 'Contents/Info.plist').write_bytes(plistlib.dumps({
            'CFBundleIdentifier': 'net.example.claude-env.chrome', 'CFBundleExecutable': 'launch',
            'CFBundlePackageType': 'APPL', 'AdditionalMetadata': 'preserve',
        }))
        self.write(self.app / 'Contents/retained', 'legacy bundle resource')
        info = (self.app / 'Contents/Info.plist').read_bytes()
        unchanged = {p: snapshot(p) for p in (profile, self.home / '.claude', self.effective.parent, old_config.parent)}
        self.assertSuccess(self.setup(CLAUDE_ENV_CONFIG=str(old_config)))
        self.assertEqual([item[0] for item in self.calls()], ['nc', 'curl', 'ps', 'lsregister', 'open'])
        self.assertEqual({p: snapshot(p) for p in unchanged}, unchanged)
        self.assertEqual((self.app / 'Contents/Info.plist').read_bytes(), info)
        self.assertTrue((self.app / 'Contents/retained').exists())

        before = snapshot(self.home)
        self.assertSuccess(self.setup())
        self.assertEqual(snapshot(self.home), before)
        self.assertEqual([item[0] for item in self.calls()][-3:], ['nc', 'curl', 'ps'])
        self.repo.rename(self.root / 'moved source')
        self.repo = self.root / 'moved source'
        self.assertSuccess(self.run_command(self.launch, CLAUDE_ENV_CONFIG=str(self.root / 'missing'),
                                            PATH='/usr/bin:/bin', LC_ALL='C'))
        launch_args = self.calls()[-1][1]
        self.assertEqual(launch_args, ['-n', '-a', str(self.chrome), '--args', f'--user-data-dir={profile}',
                                      '--proxy-server=http://127.0.0.1:17898',
                                      '--proxy-bypass-list=localhost;127.0.0.1;::1'])
        self.assertSuccess(self.run_command(self.entry, 'chrome', 'open', 'https://example.invalid/a?x=$y'))
        self.assertEqual(self.calls()[-1][1][-1], 'https://example.invalid/a?x=$y')
        cli = self.run_command(self.entry, 'cc', '--flag', 'literal ; $()', ALL_PROXY='ambient', CLI_STATUS='23')
        self.assertEqual(cli.returncode, 23, cli.stderr)
        self.assertEqual(self.calls()[-1], ['claude', ['--flag', 'literal ; $()'], self.env['PROXY_URL'], None])
        count = len(self.calls())
        self.assertSuccess(self.run_command(self.entry, 'doctor', '--no-network'))
        self.assertIn('HTTPS_PROXY=http://127.0.0.1:17898', self.run_command(self.entry, 'cc', 'env').stdout)
        for action in [(self.launch, '--register-only', 'https://example.invalid'), (self.launch, '--proxy-server=x'),
                       (self.entry, 'chrome', 'open', 'https:///missing'), (self.launch, 'https://example.invalid/a\nb'),
                       (self.entry, 'chrome', 'open', 'file:///tmp/test'), (self.entry, 'cc', 'check', 'extra')]:
            self.assertNotEqual(self.run_command(*action).returncode, 0)
        self.assertEqual(len(self.calls()), count)
        self.assertEqual({p: snapshot(p) for p in unchanged}, unchanged)
        self.assertFalse((self.repo / 'unsafe').exists())

    def test_new_app_registration_failure_recovers_without_replacing_published_entry(self):
        self.config_and_listener()
        result = self.setup(REGISTER_FAIL='1')
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('登记未完成', result.stderr)
        entry = self.entry.stat()
        launcher = self.launch.stat()
        self.assertEqual(stat.S_IMODE(self.state.stat().st_mode), 0o700)
        self.assertFalse(list(self.state.glob('registered-*')))
        activation = self.setup(ACTIVATE_FAIL='1')
        self.assertNotEqual(activation.returncode, 0)
        self.assertIn('登记未完成', activation.stderr)
        self.assertFalse(list(self.state.glob('registered-*')))
        self.assertSuccess(self.setup())
        self.assertEqual(self.entry.stat().st_ino, entry.st_ino)
        self.assertEqual(self.launch.stat().st_ino, launcher.st_ino)
        self.assertEqual(len(list(self.state.glob('registered-*'))), 1)
        self.assertEqual(len([call for call in self.calls() if call[0] == 'open']), 2)

    def test_preflight_conflicts_and_proxy_failures_are_read_only(self):
        self.config_and_listener()
        self.write(self.launch, 'foreign launcher')
        self.write(self.app / 'Contents/Info.plist', '<foreign/>')
        before = snapshot(self.home)
        self.assertIn('同名应用', self.setup().stderr)
        self.assertEqual(snapshot(self.home), before)
        shutil.rmtree(self.app)
        self.write(self.entry, 'unrelated command')
        self.entry.parent.chmod(0o700)
        self.assertIn('同名命令', self.setup().stderr)
        self.entry.unlink()
        self.config.chmod(0o644)
        self.assertIn('0600', self.setup().stderr)
        self.config.chmod(0o600)
        old = self.config.read_text()
        self.write(self.config, old + 'CHROME_DATA_DIR=$HOME/library/application support/google/cHrOmE/Default\n')
        self.assertIn('独立的 Chrome 数据目录', self.setup().stderr)
        self.write(self.config, old + 'CHROME_APP_DIR=$HOME/App Alias\n')
        (self.home / 'App Alias').symlink_to(self.home / 'Applications', target_is_directory=True)
        self.assertIn('归属不符', self.setup().stderr)
        self.write(self.config, old)
        self.config_and_listener(port=7897)
        self.assertIn('通用端口冲突', self.setup().stderr)
        self.assertEqual(self.calls(), [])
        self.config_and_listener()
        self.assertIn('出口未通过校验', self.setup(EXIT_IP='198.51.100.42').stderr)
        self.assertFalse(self.entry.exists() or self.app.exists() or self.state.exists())
        self.assertEqual([item[0] for item in self.calls()], ['nc', 'curl'])

    def test_config_discovery_uses_only_synthetic_sibling_and_rejects_checkout_config(self):
        sibling = self.root / 'claude-env-kit/config.local.env'
        self.config_and_listener(sibling)
        self.assertIn(str(sibling), self.setup('--dry-run').stdout)
        self.config_and_listener()
        self.assertIn('找到多份配置', self.setup('--dry-run').stderr)
        private = self.repo / 'native/config.local.env'
        self.write(private, 'fixture')
        self.assertIn('移到本仓外', self.setup('--dry-run', CLAUDE_ENV_CONFIG=str(sibling)).stderr)
        private.unlink()
        private = self.repo / 'private.env'
        self.write(private, 'fixture')
        self.assertIn('本仓外', self.setup('--dry-run', CLAUDE_ENV_CONFIG=str(private)).stderr)
        self.assertSuccess(self.setup(CLAUDE_ENV_CONFIG=str(sibling)))

    def interact(self, steps, **extra):
        master, slave = pty.openpty()
        with subprocess.Popen([self.repo / 'setup', 'local'], cwd=self.repo, env={**self.env, **extra}, stdin=slave,
                              stdout=subprocess.PIPE, stderr=subprocess.STDOUT) as process:
            os.close(slave)
            output = bytearray()
            deadline = time.monotonic() + 25
            def wait_for(prompt):
                while prompt.encode() not in output:
                    wait = max(0, deadline - time.monotonic())
                    if not select.select([process.stdout], [], [], wait)[0]:
                        self.fail(output.decode(errors='replace'))
                    chunk = os.read(process.stdout.fileno(), 4096)
                    if not chunk:
                        self.fail(output.decode(errors='replace'))
                    output.extend(chunk)
            try:
                for message, answer in steps:
                    wait_for(message)
                    if callable(answer):
                        answer = answer()
                    os.write(master, answer)
                tail, _ = process.communicate(timeout=20)
                return process.returncode, (output + tail).decode(errors='replace')
            finally:
                os.close(master)
                if process.poll() is None:
                    process.kill()

    def test_interactive_first_setup_creates_private_config_and_resumes_in_place(self):
        def reload_listener():
            self.assertFalse(self.entry.exists())
            self.assertEqual(stat.S_IMODE(self.config.stat().st_mode), 0o600)
            self.assertIn('EXPECTED_EXIT_IP=203.0.113.8', self.config.read_text())
            self.assertEqual([call[0] for call in self.calls()], ['network-plan', 'network-apply'])
            self.listener()
            return b'y\n'

        status, output = self.interact([
            ('专用代理端口：', b'17898\n203.0.113.8\n'), ('预览专用监听配置', b'y\n'),
            ('普通代理组名称', b'Normal ; $()\n'), ('确认进入维护时间', b'y\n'),
            ('在本命令内重试', reload_listener),
        ])
        self.assertEqual(status, 0, output)
        self.assertIn('请先手动退出 Clash Verge', output)
        self.assertIn('请手动重新打开 Clash Verge', output)
        self.assertTrue(self.entry.is_file() and self.launch.is_file())

    def test_missing_listener_helper_needs_maintenance_and_never_runs_on_exit_mismatch(self):
        self.config_and_listener()
        code, output = self.interact([('在本命令内重试', b'n\n')], EXIT_IP='198.51.100.12')
        self.assertNotEqual(code, 0, output)
        self.assertNotIn('预览专用监听配置', output)
        self.effective.unlink()
        self.assertNotEqual(self.setup().returncode, 0)
        code, output = self.interact([('预览专用监听配置', b'y\n'), ('普通代理组名称', b'Normal ; $()\n'),
                                      ('确认进入维护时间', b'n\n'), ('在本命令内重试', b'n\n')])
        self.assertNotEqual(code, 0, output)
        self.assertEqual([call[0] for call in self.calls()], ['nc', 'curl', 'network-plan'])
        self.assertFalse(self.state.exists())

    def test_real_helper_recognizes_existing_disk_listener_before_manual_reload(self):
        shutil.copy2(SOURCE / 'network_setup.py', self.repo / 'native/production_network_setup.py')
        shutil.copy2(SOURCE / 'network_merge.rb', self.repo / 'native')
        self.write(self.repo / 'native/network_setup.py', '''
from pathlib import Path
import sys
sys.path.insert(0, str(Path(__file__).parent))
import production_network_setup as network

def forbidden(*args, **kwargs):
    raise AssertionError('An already configured listener must never probe the host')

network.check_port = network.require_verge_closed = network.offline_validate = forbidden
sys.exit(network.main())
''')
        self.config_and_listener()
        self.write(self.effective, 'mixed-port: 7897\n')
        self.write(self.effective.parent / 'config.yaml', 'mixed-port: 7897\n')
        self.write(self.effective.parent / 'profiles.yaml',
                   'current: fixture\nitems:\n- {uid: fixture, type: local, file: fixture.yaml}\n')
        self.write(self.effective.parent / 'profiles/fixture.yaml', '''proxy-groups:
- {name: Normal, type: select, proxies: [DIRECT]}
listeners:
- {name: dedicated, type: mixed, listen: 127.0.0.1, port: 17898, proxy: Normal}
''')

        def reload_listener():
            self.assertFalse(self.state.exists())
            self.assertEqual(self.calls(), [])
            self.listener()
            return b'y\n'

        status, output = self.interact([('预览专用监听配置', b'y\n'), ('普通代理组名称', b'Normal\n'),
                                        ('在本命令内重试', reload_listener)])
        self.assertEqual(status, 0, output)
        self.assertIn('磁盘配置已包含符合要求的监听', output)
        self.assertNotIn('确认进入维护时间', output)
        self.assertFalse((self.state / 'network-backups').exists())

    def test_existing_chrome_process_requires_expected_proxy_and_never_stops_it(self):
        profile = self.home / 'dedicated'
        result = subprocess.CompletedProcess([], 0, '123 /Applications/Google Chrome.app/Contents/MacOS/Google Chrome\n', '')
        args = ['Google Chrome', f'--user-data-dir={profile}', '--proxy-server=http://127.0.0.1:17898']
        with patch.object(runtime.subprocess, 'run', return_value=result), \
             patch.object(runtime, 'process_start', return_value=(Path('Google Chrome'), args, b'')):
            self.assertEqual(runtime.chrome_running('mock-ps', profile, 17898), 'matching')
            self.assertEqual(runtime.chrome_running('mock-ps', profile, 18888), 'different')
            args.append('--no-proxy-server')
            self.assertEqual(runtime.chrome_running('mock-ps', profile, 17898), 'different')
            args.append('--type=renderer')
            self.assertEqual(runtime.chrome_running('mock-ps', profile, 17898), 'stopped')

    def test_environment_doctor_offline_and_selected_profile(self):
        self.config_and_listener()
        profile = self.home / 'Selected Chrome'
        self.write(profile / 'Default/Preferences', json.dumps({
            'intl': {'accept_languages': 'fr-CA,fr'}, 'unrelated': 'private-fixture'}))
        self.write(self.entry, '#!/bin/sh\n# standalone kit\n', 0o700)
        before = snapshot(self.home)
        direct = self.setup('doctor', '--environment', '--chrome-dir', str(profile))
        self.assertSuccess(direct)
        self.assertEqual(snapshot(self.home), before)
        self.assertEqual([entry[0] for entry in self.calls()], ['osascript', 'ps'])
        self.entry.unlink()
        self.entry.parent.chmod(0o700)
        self.assertSuccess(self.setup())
        self.effective.unlink()
        before = snapshot(self.home)
        offset = len(self.calls())
        report = self.run_command(self.entry, 'doctor', '--environment', '--chrome-dir', str(profile))
        self.assertSuccess(report)
        self.assertEqual(direct.stdout, report.stdout)
        for field in ('AppleLanguages=["fr-CA"]', 'AppleLocale="fr_CA"', '/example/Test Handler.app',
                      'Bundle ID="example.test"', str(profile), 'intl.accept_languages="fr-CA,fr"',
                      'NOT-RUN 实际请求的 Accept-Language', 'NOT-RUN 未观察到匹配的 Claude Code 进程'):
            self.assertIn(field, report.stdout)
        self.assertNotIn('private-fixture', report.stdout)
        self.assertEqual([entry[0] for entry in self.calls()[offset:]], ['osascript', 'ps'])
        self.assertEqual(snapshot(self.home), before)
        for options in [('--chrome-dir',), ('--claude-dir', 'relative'), ('--other', str(profile)),
                        ('--chrome-dir', str(self.home / 'Library/Application Support/Google/Chrome'))]:
            self.assertNotEqual(self.run_command(self.entry, 'doctor', '--environment', *options).returncode, 0)

    def test_environment_chrome_reports_only_selected_main_process(self):
        profile = self.home / 'Selected Chrome'
        chrome = self.chrome / 'Contents/MacOS/Google Chrome'
        args = ['--user-data-dir', str(profile), '-AppleLanguages', '(en-US)', '--lang=en-US',
                '--proxy-server=http://private-fixture.invalid', 'https://private-tab.invalid']
        processes = [(chrome, args, b''), (chrome, [*args, '--type=renderer'], b''),
                     (chrome, ['--user-data-dir=/other', '--lang=other'], b'')]
        output = StringIO()
        with patch.object(runtime, 'process_start', side_effect=processes), redirect_stdout(output):
            runtime.report_chrome([(pid, str(chrome)) for pid in (1, 2, 3)], profile, self.home)
        report = output.getvalue()
        self.assertIn('Chrome PID 1 启动参数 -AppleLanguages=["(en-US)"] --lang=["en-US"] --proxy-server=已设置', report)
        self.assertEqual(report.count('Chrome PID'), 1)
        self.assertNotIn('private-', report)

    @unittest.skipUnless(sys.platform == 'darwin', 'macOS process startup data')
    def test_environment_doctor_reads_only_matching_cli_locale(self):
        self.config_and_listener()
        shutil.copyfile('/bin/sleep', self.bin / 'claude')
        self.assertSuccess(self.setup())
        config_dir = str(self.home / 'Selected CLI')
        process = subprocess.Popen([self.bin / 'claude', '60'], env={
            'LANG': 'en_US.UTF-8', 'LC_ALL': 'C', 'CLAUDE_CONFIG_DIR': config_dir,
            'HTTPS_PROXY': 'http://private-fixture.invalid', 'UNRELATED': 'secret-fixture'})
        try:
            args = (self.entry, 'doctor', '--environment')
            env = dict(PROCESS_ROWS=f'{process.pid} {self.bin / "claude"}', CLAUDE_CONFIG_DIR=config_dir)
            expected = f'Claude Code PID {process.pid} 启动环境 LANG="en_US.UTF-8" LC_ALL="C"'
            for options, match in [((), False), (('--claude-dir', str(self.home / 'other')), False),
                                   (('--claude-dir', config_dir), True)]:
                report = self.run_command(*args, *options, **env)
                self.assertSuccess(report)
                self.assertEqual(expected in report.stdout, match, report.stdout)
                self.assertNotIn('private-fixture', report.stdout)
                self.assertNotIn('secret-fixture', report.stdout)
        finally:
            process.terminate()
            process.wait()

    def test_active_matching_browser_receives_normal_open_and_mismatch_blocks_it(self):
        settings = self.root / 'settings.json'
        tools = {'chrome': str(self.chrome), 'open': 'mock-open', 'ruby': 'mock-ruby', 'ps': 'mock-ps'}
        self.write(settings, json.dumps({'config': str(self.config), 'tools': tools}))
        profile = self.home / 'dedicated'
        loaded = (profile, self.app), 17898, '203.0.113.8'
        with patch.dict(os.environ, self.env, clear=True), patch.object(runtime, 'load_config', return_value=loaded), \
             patch.object(runtime, 'check_listener'), patch.object(runtime, 'check_proxy'), \
             patch.object(runtime, 'chrome_running', return_value='matching') as running, \
             patch.object(runtime.subprocess, 'run', return_value=subprocess.CompletedProcess([], 0)) as run:
            runtime.main(settings, ['chrome', 'open'])
            calls = run.call_args.args[0]
            self.assertEqual(calls[:5], ['mock-open', '-n', '-a', str(self.chrome), '--args'])
            self.assertIn(f'--user-data-dir={profile}', calls)
            running.return_value = 'different'
            run.reset_mock()
            with self.assertRaisesRegex(runtime.SetupError, '正在使用其他代理'):
                runtime.main(settings, ['chrome', 'open'])
            run.assert_not_called()


if __name__ == '__main__':
    unittest.main()
