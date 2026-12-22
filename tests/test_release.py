"""Exercise real release archives, loopback process and installer in a disposable HOME."""
from contextlib import redirect_stdout
import io
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import time
import unittest
from unittest.mock import patch
import zipfile

from test_vm_web import ConsoleTestCase
from vmsetup import guest, release, maintenance, engine

ROOT = Path(__file__).resolve().parents[1]


class ConnectTests(unittest.TestCase):
    def test_retry_during_upgrade_without_launching_duplicate(self):
        import launcher
        link = "http://127.0.0.1:1234/#write=" + "x"*43
        with patch.object(launcher.socket, "socket") as sock, patch.object(launcher.subprocess, "Popen") as spawn:
            client = sock.return_value.__enter__.return_value
            client.recv.side_effect = [ConnectionResetError(), BrokenPipeError(), TimeoutError(), launcher.socket.timeout(), b"", link.encode()]
            self.assertEqual(launcher.connect(), link)
            spawn.assert_not_called()


class ReleaseTests(ConsoleTestCase):
    def setUp(self):
        super().setUp()
        self.version = '1.0.0'
        self.command = release.root() / 'bin/asvm'
        self.assets = {}
        for version in ('1.0.0', '1.0.1'):
            target = self.home / version
            subprocess.run([sys.executable, '-I', '-B', ROOT / 'scripts/build-release.py', version, target],
                           capture_output=True, check=True)
            subprocess.run(['/bin/sh', '-n', target / 'install.sh'], check=True)
            self.assets[version] = (target / release.PACKAGE).read_bytes()
        def fetch(url, limit):
            if url == '/latest/download/release.json':
                return (self.home / self.version / 'release.json').read_bytes()
            self.assertEqual(url, '/download/v' + self.version + '/' + release.PACKAGE)
            return self.assets[self.version]
        for mock in (patch.object(release, 'fetch', side_effect=fetch),
                     patch.dict(os.environ, PATH='/usr/bin:/bin:/usr/sbin:/sbin')):
            mock.start()
            self.addCleanup(mock.stop)

    def install(self):
        with patch.object(os, 'execv') as launch, redirect_stdout(io.StringIO()):
            release.install()
            launch.assert_called_once_with(self.command, [str(self.command)])

    def test_install_status_reuse_idle_restart_and_upgrade(self):
        self.install()
        self.install()
        profile = self.home / '.zprofile'
        self.assertEqual(profile.read_text().count(release.PATH_LINE), 1)
        folder = self.home / 'DevTools/state/asvm/envs'
        (folder / 'keep').write_bytes(b'user data')
        current = release.root() / 'releases/1.0.0'
        self.assertEqual({str(p.relative_to(current)) for p in current.rglob('*') if p.is_file()},
                         release.FILES)
        env = {'HOME': str(self.home), 'PATH': str(self.command.parent) + ':/bin:/usr/bin'}
        result = subprocess.run(['asvm', 'status'], env=env, cwd='/', capture_output=True, text=True, timeout=10)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('1.0.0', result.stdout)
        self.assertFalse((release.root() / 'console.sock').exists())
        for args in (['--ready'], ['status', '--json'], ['vm'], ['--start']):
            self.assertNotEqual(subprocess.run(['asvm', *args], env=env, cwd='/', capture_output=True).returncode, 0)
        client = '''import sys, os
sys.path.insert(0, sys.argv[1])
import launcher
os.chdir(launcher.release.root())
real = launcher.subprocess.Popen
def child(args, **kwargs):
    args[4] = args[4].replace("launcher.serve()", "launcher.IDLE=1.5; launcher.serve()")
    return real(args, **kwargs)
launcher.subprocess.Popen = child
print(launcher.connect())
'''
        def start(path=current):
            return subprocess.check_output([sys.executable, '-I', '-B', '-c', client, path],
                                           cwd='/', env=env, timeout=15)
        first = start()
        self.assertTrue(first.startswith(b'http://127.0.0.1:'))
        self.assertTrue(start() == first)
        ipc = release.root() / 'console.sock'
        for _ in range(70):
            if not ipc.exists():
                break
            time.sleep(.1)
        self.assertFalse(ipc.exists())
        self.assertTrue(start() != first)
        self.version = '1.0.1'
        with patch.object(guest, 'ROOT', current):
            self.assertEqual(guest.profiles(), folder)
            body = dict(kind='project', name='', remove=False)
            ticket = self.post('maintenance/preview', body)['ticket']
            clean = self.assets[self.version]
            self.assets[self.version] = b'bad digest'
            self.post('maintenance/apply', dict(ticket=ticket, confirmed=True), expected=409)
            self.assertEqual(release.active(), '1.0.0')
            self.assertTrue(current.is_dir())
            older = self.copy_release(current, '0.9.9')
            self.assets[self.version] = clean
            ticket = self.post('maintenance/preview', body)['ticket']
            self.post('maintenance/apply', dict(ticket=ticket, confirmed=True))
            self.assertEqual(release.active(), '1.0.1')
            self.assertTrue(self.server.stopping)
            self.assertFalse(current.exists())
            self.assertFalse(older.exists())
            self.assertEqual((folder / 'keep').read_bytes(), b'user data')
        self.assertIn(b'1.0.1', subprocess.check_output(['asvm', 'status'], cwd='/', env=env, timeout=8))

        # Simulate the leftovers of a successful upgrade by a pre-cleanup updater.
        for _ in range(70):
            if not ipc.exists():
                break
            time.sleep(.1)
        updated = current.parent / self.version
        self.copy_release(updated, current.name)
        self.assertTrue(start(updated).startswith(b'http://127.0.0.1:'))
        self.assertFalse(current.exists())

    def copy_release(self, source, version):
        folder = shutil.copytree(source, source.parent / version)
        (folder / 'VERSION').write_text(version + '\n')
        return folder

    def test_upgrade_preserves_unrecognized_entries_and_tolerates_cleanup_failure(self):
        self.install()
        current = release.root() / 'releases/1.0.0'
        extra, wrong, missing, linked, empty, newer = [
            self.copy_release(current, name)
            for name in ('0.1.0', '0.1.1', '0.1.2', '0.1.3', '0.1.4', '2.0.0')]
        (extra / 'host/notes').write_bytes(b'keep')
        (wrong / 'VERSION').write_text('0.0.0\n')
        (missing / 'LICENSE').unlink()
        (linked / 'LICENSE').unlink()
        (linked / 'LICENSE').symlink_to(extra / 'LICENSE')
        (empty / 'empty').mkdir()
        link = current.parent / '0.1.5'
        link.symlink_to(extra)
        real = Path.unlink

        def remove(path, *args, **kwargs):
            if current in path.parents:
                raise PermissionError
            return real(path, *args, **kwargs)

        self.version = '1.0.1'
        with patch.object(Path, 'unlink', remove):
            release.publish(release.latest(), current.name)
        self.assertEqual(release.active(), self.version)
        self.assertTrue(current.exists())
        with release.lock('install.lock'):
            release.prune(self.version)
        self.assertFalse(current.exists())
        for path in (extra, wrong, missing, linked, empty, newer):
            self.assertTrue(path.is_dir(), path)
        self.assertTrue(link.is_symlink())
        self.assertTrue((linked / 'LICENSE').is_symlink())
        self.assertEqual((extra / 'host/notes').read_bytes(), b'keep')

    def test_conflicts_and_unsafe_bundle(self):
        self.home.chmod(0o700)
        old = self.home / 'asvm'
        old.write_bytes(b'old')
        old.chmod(0o700)
        with patch.dict(os.environ, PATH=str(self.home)), self.assertRaises(release.Error):
            release.install()
        self.assertEqual(old.read_bytes(), b'old')
        archive = io.BytesIO(self.assets[self.version])
        with zipfile.ZipFile(archive, 'a') as bundle:
            bundle.writestr('../outside', 'bad')
        self.assets[self.version] = archive.getvalue()
        with self.assertRaises(release.Error):
            release.publish(dict(version=self.version, sha256=release.sha256(archive.getvalue()).hexdigest()), None)
        self.assertFalse(self.command.exists())
        self.assertFalse((release.root() / 'outside').exists())

    def test_vm_control_repair_uninstall_and_recovery(self):
        from test_vm_guest import request
        self.install()
        current = release.root() / 'releases/1.0.0'
        tools = self.home / 'bin'
        tools.mkdir()
        lc = tools / 'launchctl'
        lc.write_text('#!/bin/sh\nexit 113\n')
        lc.chmod(0o700)
        safe_path = str(tools) + ':' + guest.assets.SAFE_PATH
        real_run = guest.assets.run

        def isolated_run(args, *rest, **kwargs):
            if args[0] == '/bin/launchctl':
                self.assertEqual(args[1], 'print')
                args = [str(lc), *args[1:]]
            else:
                self.assertIn(args[0], (str(current / 'bin/deploy.sh'), str(wrapper)))
            return real_run(args, *rest, **kwargs)

        with patch.object(guest, 'ROOT', current), patch.object(maintenance, 'SAFE_PATH', safe_path), \
                patch.object(guest.assets, 'run', side_effect=isolated_run):
            ctx = guest._context(request(), 7897)
            name = ctx['name']
            engine._directory(name, create=True)
            for path in ('profile_dir', 'state_dir', 'instance'):
                ctx[path].mkdir(parents=True, mode=0o700)
            ctx.update(ports=guest._allocate(ctx), first_hop_sha256='0'*64,
                       env={'HOME': str(self.home), 'PATH': safe_path})
            ctx['source'].write_bytes(b'fixture')
            (ctx['instance'] / 'lima.yaml').write_bytes(b'fixture')
            disk = ctx['instance'] / 'disk'
            disk.write_bytes(b'preserve')
            wrapper = ctx['wrapper']
            wrapper.write_text('#!/bin/sh\ncase "$1" in\nlist) echo Stopped;;\n'
                               'template) cp "$4" "$5";;\nvalidate) exit 0;;\n*) exit 1;;\nesac\n')
            wrapper.chmod(0o700)
            ctx['profile_path'].write_bytes(guest._host_profile(ctx))
            ctx['profile_path'].chmod(0o600)
            guest._deploy(ctx, diff=False)
            files = guest.control_paths(ctx)
            def sha(p):
                return guest.assets.digest(p.read_bytes())
            owner = dict(version=1, wrapper=sha(wrapper), profiles=[sha(ctx['profile_path'])],
                         yaml_sha256=sha(ctx['source']), live_yaml_sha256=sha(ctx['source']),
                         controls={p.name: sha(p) for p in files})
            guest._save_owner(ctx, owner)
            body = dict(kind='vm', name=name, remove=False)
            self.assertFalse(self.post('maintenance/preview', body)['changes'])
            ctl = ctx['state_dir'] / 'ctl.sh'
            launch = dict(kind="vm", name=name, confirmed=True)
            with patch("vmsetup.web.open_terminal") as opened:
                self.post("terminal", launch, expected=409)
                self.server.next_terminal = 0
                with patch("vmsetup.instances.Target.vm_state", return_value="Running"):
                    self.assertTrue(self.post("terminal", launch)["opened"])
                    opened.assert_called_once_with([str(ctl), "claude"])
                    self.server.next_terminal = 0
                    with engine._instance_lock(engine._directory(name), create=True):
                        self.post("terminal", launch, expected=409)
                    self.assertEqual(opened.call_count, 1)
            ctl.write_bytes(b'previous release')
            owner['controls'][ctl.name] = sha(ctl)
            guest._save_owner(ctx, owner)
            self.server.next_terminal = 0
            with patch("vmsetup.web.open_terminal") as opened, patch("vmsetup.instances.Target.vm_state", return_value="Running"):
                self.post("terminal", launch, expected=409)
                opened.assert_not_called()
            upgrade = self.post('maintenance/preview', body)
            self.assertIn('更新 ctl.sh', upgrade['changes'])
            self.post('maintenance/apply', dict(ticket=upgrade['ticket'], confirmed=True))
            self.assertEqual(ctl.read_bytes(), (current / 'host/ctl.sh').read_bytes())
            ctl.unlink()
            fix = self.post('maintenance/preview', body)
            self.assertEqual(fix['changes'], ['补齐 ctl.sh'])
            self.post('maintenance/apply', dict(ticket=fix['ticket'], confirmed=True))
            self.assertTrue(ctl.is_file())
            plan = self.post('maintenance/preview', dict(body, remove=True))
            self.assertEqual(len(plan['changes']), len(files))
            self.post('maintenance/apply', dict(ticket=plan['ticket'], confirmed=True))
            self.assertFalse(any(p.exists() for p in files))
            self.assertEqual(disk.read_bytes(), b'preserve')
            self.assertEqual(sha(ctx['state_dir'] / 'env.sh'), owner['profiles'][0])
            fix = self.post('maintenance/preview', body)
            self.post('maintenance/apply', dict(ticket=fix['ticket'], confirmed=True))
            self.assertEqual(guest._deploy(ctx, diff=True), 0)
            ctl.write_bytes(b'foreign')
            self.post('maintenance/preview', dict(body, remove=True), expected=409)
            self.assertEqual(ctl.read_bytes(), b'foreign')
