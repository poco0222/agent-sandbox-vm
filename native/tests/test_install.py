"""Host command boundary and shared deployment safeguards with synthetic data only."""
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from native import install, runtime


class HostTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.home = Path(directory.name).resolve()

    def test_retired_commands_do_not_dispatch_or_write(self):
        for tool in ('python3', 'open'):
            path = self.home / tool
            path.write_text('#!/bin/sh\n: > "$HOME/dispatched"\nexit 1\n')
            path.chmod(0o700)
        env = {'HOME': str(self.home), 'PATH': f'{self.home}:/usr/bin:/bin'}
        def run(*args):
            return subprocess.run([ROOT / 'setup', *args], env=env, cwd=self.home, stdin=subprocess.DEVNULL,
                                  capture_output=True, text=True, timeout=5)
        help_text = run('--help')
        self.assertEqual(help_text.returncode, 2)
        self.assertIn('asvm', help_text.stderr)
        self.assertNotIn('./setup vm', help_text.stderr)
        self.assertEqual(run('vm', '--dry-run').returncode, 2)
        self.assertNotIn('local', help_text.stdout)
        self.assertNotIn('doctor', help_text.stdout)
        for args in ([], ['--dry-run'], ['doctor', '--environment'], ['--help'],
                     ['--subscription-file', '/unused'], ['doctor', '--environment', '--chrome-dir', '/unused']):
            with self.subTest(args=args):
                result = run('local', *args)
                self.assertEqual(result.returncode, 2)
                self.assertEqual(result.stdout, '')
                self.assertEqual(result.stderr, help_text.stderr)
                self.assertEqual(sorted(p.name for p in self.home.iterdir()), ['open', 'python3'])

    def test_unnamed_runtime_settings_cannot_launch(self):
        settings = self.home / 'settings.json'
        settings.write_text(json.dumps({'config': str(self.home / 'unused'), 'tools': {}}))
        with patch.object(runtime, 'isolated_main') as start:
            for args in (['cc'], ['doctor', '--environment'], ['chrome', 'open']):
                with self.assertRaisesRegex(runtime.SetupError, '独立环境名称'):
                    runtime.main(settings, args)
            start.assert_not_called()

    def test_lock_serializes_shared_publication(self):
        with install.install_lock(self.home):
            with self.assertRaises(runtime.SetupError), install.install_lock(self.home):
                self.fail('second publisher acquired the lock')
        with install.install_lock(self.home):
            self.assertEqual((self.home / '.install.lock').stat().st_mode & 0o777, 0o600)

    def test_private_files_cannot_replace_foreign_paths(self):
        original = self.home / 'original'
        install.write_file(original, b'keep', 0o600, exclusive=True)
        with self.assertRaises(FileExistsError):
            install.write_file(original, b'overwrite', 0o600, exclusive=True)
        link = self.home / 'link'
        link.symlink_to(original)
        with self.assertRaises(runtime.SetupError):
            install.write_file(link, b'overwrite', 0o600)
        self.assertEqual(original.read_bytes(), b'keep')
        self.assertTrue(link.is_symlink())

    def test_existing_browser_needs_all_isolation_flags(self):
        profile = self.home / 'dedicated'
        args = ['Google Chrome', f'--user-data-dir={profile}', '--proxy-server=' + runtime.proxy_url(41001),
                '--force-webrtc-ip-handling-policy=' + runtime.WEBRTC, '-AppleLanguages', runtime.LANGUAGES,
                '--proxy-bypass-list=' + runtime.BYPASS]
        with patch.object(runtime, 'user_processes', return_value=[(123, 'Google Chrome')]), \
             patch.object(runtime, 'process_start', return_value=args):
            self.assertEqual(runtime.chrome_running('ps', profile, 41001), 'matching')
            self.assertEqual(runtime.chrome_running('ps', profile, 41002), 'different')
            args.append('--no-proxy-server')
            self.assertEqual(runtime.chrome_running('ps', profile, 41001), 'different')
            del args[-2:]
            self.assertEqual(runtime.chrome_running('ps', profile, 41001), 'different')
            args.append('--type=renderer')
            self.assertEqual(runtime.chrome_running('ps', profile, 41001), 'stopped')


if __name__ == '__main__':
    unittest.main()
