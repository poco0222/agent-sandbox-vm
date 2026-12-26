"""Offline maintenance with real control receipts and locks, simulated launchd and Lima."""
from contextlib import ExitStack
import fcntl
import os
from pathlib import Path
import plistlib
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from vmsetup import engine, guest, maintenance as m


class IdleMaintenance(unittest.TestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        self.home = Path(stack.enter_context(tempfile.TemporaryDirectory())).resolve()
        stack.enter_context(patch.dict(os.environ, HOME=str(self.home)))
        self.loaded = {}
        self.calls = []
        self.fail = self.stuck = None
        self.other, _ = self.install('other')
        self.ctx, self.owner = self.install('demo')
        self.vm, self.tunnel = guest.control_paths(self.ctx)[-2:]
        self.directory = engine._directory('demo', create=True)
        stack.enter_context(patch.object(m, 'vm_context', side_effect=self.context))
        stack.enter_context(patch.object(guest.assets, 'run', side_effect=self.launchctl))
        self.state = stack.enter_context(patch.object(guest, '_state', return_value='Stopped'))
        self.deploy = stack.enter_context(patch.object(guest, '_deploy', return_value=0))
        self.sync = stack.enter_context(patch.object(guest, 'sync_controls'))

    def context(self, name):
        self.assertEqual(name, 'demo')
        return self.ctx, self.owner

    def install(self, name):
        state = self.home / (name + '-vm')
        lima = self.home / '.lima-asvm'
        for directory in (state, lima, self.home / 'Library/LaunchAgents'):
            directory.mkdir(mode=0o700, parents=True, exist_ok=True)
        ctx = dict(home=self.home, name=name, state_dir=state, lima_home=lima,
                   wrapper=state / 'asvm-limactl', profile_path=state / 'profile')
        ctx['wrapper'].write_bytes(b'fixture')
        owner = dict(controls={}, wrapper=m.digest(b'fixture'))
        for path in guest.control_paths(ctx):
            if path.suffix == '.plist':
                unit = path.stem.split('.')[-1]
                path.write_text(guest._render(f'launchd/{unit}.plist.tmpl', dict(
                    ENV_NAME=name, STATE_DIR=state, LIMA_BIN=ctx['wrapper'], LIMA_BIN_DIR=state,
                    LIMA_HOME=lima, LIMA_INSTANCE=name)))
                args = plistlib.loads(path.read_bytes())['ProgramArguments']
                target = self.target(path)
                self.loaded[target] = '\n'.join([
                    target + ' = {', '\tpath = ' + str(path), '\tstate = not running',
                    '\tprogram = ' + args[0], '\targuments = {', *['\t\t' + a for a in args],
                    '\t}', '\tresource coalition = {', '\t\tstate = active', '\t}', '}', ''])
            else:
                path.write_bytes((guest.ROOT / 'host' / path.name).read_bytes())
            path.chmod(0o700 if path.suffix == '.sh' else 0o600)
            owner['controls'][path.name] = m.digest(path.read_bytes())
        return ctx, owner

    def target(self, path):
        return f'gui/{os.getuid()}/{path.stem}'

    def launchctl(self, args, message, *, allowed=(0,), **kwargs):
        binary, action, target = args
        self.assertEqual(binary, '/bin/launchctl')
        self.assertTrue(target.startswith(f'gui/{os.getuid()}/local.demo.'))
        self.calls.append((action, target))
        if action == 'bootout':
            if target == self.fail:
                raise guest.GuestError(message)
            if target != self.stuck:
                del self.loaded[target]
            return subprocess.CompletedProcess(args, 0)
        self.assertEqual(action, 'print')
        code = 0 if target in self.loaded else 113
        self.assertIn(code, allowed)
        return subprocess.CompletedProcess(args, code, self.loaded.get(target, '').encode())

    def snapshot(self, ctx):
        return {p: (p.read_bytes(), m.local.stamp(p)) for p in guest.control_paths(ctx)}

    def test_preview_then_remove(self):
        other = self.snapshot(self.other)
        before = self.snapshot(self.ctx)
        loaded = self.loaded.copy()
        plan = m.preview('vm', 'demo', True)
        self.assertEqual(loaded, self.loaded)
        self.assertTrue(all(action == 'print' for action, _ in self.calls))
        self.assertEqual(before, self.snapshot(self.ctx))
        self.assertIn(self.tunnel.stem, plan[0][0])
        self.assertIn(self.vm.stem, plan[0][1])
        m.apply('vm', 'demo', True, plan)
        self.assertEqual([t for a, t in self.calls if a == 'bootout'],
                         [self.target(self.tunnel), self.target(self.vm)])
        self.assertEqual(other, self.snapshot(self.other))
        self.assertEqual(self.loaded, {self.target(p): loaded[self.target(p)]
                                       for p in guest.control_paths(self.other)[-2:]})
        self.assertFalse(any(p.exists() for p in before))

    def test_refuse_active_ambiguous_or_foreign(self):
        target = self.target(self.vm)
        original = self.loaded[target]
        for old, new in (
                ('not running', 'running'), ('not running', 'waiting'),
                ('not running', 'not running\n\tpid = 123'),
                ('not running', 'not running\n\tpid = 0'),
                ('not running', 'not running\n\tstate = running'),
                ('\tstate = not running', ''), ('\tprogram = ', '\tother = '),
                ('\tprogram = ', '\tprogram = /foreign'), ('\tpath = ', '\tpath = /foreign'),
                ('\t\tdemo', '\t\tother'), ('\t\tstart', '\t\tstart\n\t\textra'),
                ('\targuments = {', '\tother = {'), (target, target + '-other'),
                ('\tpath = ', '\tenvironment = {\n\t\tpath = '),
                ('\tstate = not running', '\tstate = running\n\tother = {\n\t\tstate = not running\n\t}')):
            with self.subTest(new=new), self.assertRaises(m.Problem):
                self.loaded[target] = original.replace(old, new, 1)
                m.preview('vm', 'demo', True)
        self.loaded[target] = original
        for state in ('Running', 'Broken', ''):
            with self.subTest(state=state), self.assertRaises(m.Problem):
                self.state.return_value = state
                m.preview('vm', 'demo', True)
        self.state.return_value = 'Stopped'
        self.loaded[self.target(self.tunnel)] = ''
        with self.assertRaises(m.Problem):
            m.preview('vm', 'demo', True)
        self.assertTrue(all(a == 'print' for a, _ in self.calls))

    def test_marker_and_foreign_or_missing_plist(self):
        marker = self.ctx['state_dir'] / '.tunnel-enabled'
        marker.symlink_to('absent')
        with self.assertRaises(m.Problem):
            m.preview('vm', 'demo', True)
        self.assertTrue(marker.is_symlink())
        marker.unlink()
        self.vm.write_bytes(guest.control_paths(self.other)[-2].read_bytes())
        with self.assertRaises(m.Problem):
            m.preview('vm', 'demo', True)
        self.vm.unlink()
        with self.assertRaises(m.Problem):
            m.preview('vm', 'demo', True)
        del self.loaded[self.target(self.vm)]
        self.assertIn('补齐 ' + self.vm.name, m.preview('vm', 'demo', False)[0])

    def test_drift_after_preview_and_during_diff(self):
        plan = m.preview('vm', 'demo', False)
        original = self.loaded.pop(self.target(self.vm))
        with self.assertRaises(m.Problem):
            m.apply('vm', 'demo', False, plan)
        self.loaded[self.target(self.vm)] = original
        marker = self.ctx['state_dir'] / '.tunnel-enabled'
        self.deploy.side_effect = lambda *args, **kw: marker.touch()
        with self.assertRaises(m.Problem):
            m.apply('vm', 'demo', False, plan)
        self.assertTrue(marker.exists())
        self.sync.assert_not_called()
        self.assertTrue(all(a == 'print' for a, _ in self.calls))

    def test_failed_second_bootout_then_repair(self):
        before = self.snapshot(self.ctx)
        self.fail = self.target(self.vm)
        plan = m.preview('vm', 'demo', False)
        with self.assertRaisesRegex(m.Problem, '重新预览'):
            m.apply('vm', 'demo', False, plan)
        self.assertEqual(before, self.snapshot(self.ctx))
        self.sync.assert_not_called()
        self.fail = None
        plan = m.preview('vm', 'demo', False)
        self.assertEqual(plan[0], ['卸载空闲服务 ' + self.vm.stem])
        m.apply('vm', 'demo', False, plan)
        self.sync.assert_called_once_with(self.ctx, self.owner)
        self.assertEqual([t for a, t in self.calls if a == 'bootout'],
                         [self.target(self.tunnel), self.target(self.vm), self.target(self.vm)])
        self.assertTrue(all(call.kwargs['diff'] for call in self.deploy.call_args_list))

    def test_bootout_without_113_preserves_files(self):
        before = self.snapshot(self.ctx)
        self.stuck = self.target(self.tunnel)
        plan = m.preview('vm', 'demo', True)
        with self.assertRaisesRegex(m.Problem, '重新预览'):
            m.apply('vm', 'demo', True, plan)
        self.assertEqual(before, self.snapshot(self.ctx))
        self.assertEqual(self.calls[-2:], [('bootout', self.stuck), ('print', self.stuck)])

    def test_recheck_before_second_bootout_with_all_locks_held(self):
        before = self.snapshot(self.ctx)
        plan = m.preview('vm', 'demo', True)

        def intervene(args, *rest, **kwargs):
            result = self.launchctl(args, *rest, **kwargs)
            if args[1] == 'bootout':
                for path in (self.directory / 'run.lock', self.ctx['lima_home'] / '.asvm-prepare.lock',
                             self.ctx['state_dir'] / '.vm-lifecycle.lock'):
                    with path.open() as handle, self.assertRaises(BlockingIOError):
                        fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
                target = self.target(self.vm)
                self.loaded[target] = self.loaded[target].replace('not running', 'running')
            return result

        guest.assets.run.side_effect = intervene
        with self.assertRaises(m.Problem):
            m.apply('vm', 'demo', True, plan)
        self.assertEqual(before, self.snapshot(self.ctx))
        self.assertEqual([t for a, t in self.calls if a == 'bootout'], [self.target(self.tunnel)])

    def test_missing_receipt_or_legacy_job(self):
        legacy = f'gui/{os.getuid()}/local.demo.schedule'
        self.loaded[legacy] = 'loaded'
        with self.assertRaises(m.Problem):
            m.preview('vm', 'demo', True)
        del self.loaded[legacy]
        self.owner['controls'] = {}
        with self.assertRaises(m.Problem):
            m.preview('vm', 'demo', True)
        self.assertTrue(all(a == 'print' for a, _ in self.calls))

    def test_unloaded_jobs_and_wrong_target(self):
        for p in (self.vm, self.tunnel):
            del self.loaded[self.target(p)]
        self.assertEqual(m.preview('vm', 'demo', False)[0], [])
        plan = m.preview('vm', 'demo', True)
        with self.assertRaisesRegex(m.Problem, '重新预览'):
            m.apply('vm', 'other', True, plan)
        self.assertFalse((self.ctx['state_dir'] / '.vm-lifecycle.lock').exists())
        m.apply('vm', 'demo', True, plan)
        self.assertTrue(all(a == 'print' for a, _ in self.calls))

    def test_missing_directory(self):
        for p in (self.vm, self.tunnel):
            del self.loaded[self.target(p)]
        self.directory.rmdir()
        with self.assertRaisesRegex(m.Problem, '目录'):
            plan = m.preview('vm', 'demo', True)
            m.apply('vm', 'demo', True, plan)
        self.assertFalse(self.directory.exists())

    def test_lifecycle_busy(self):
        for p in (self.vm, self.tunnel):
            del self.loaded[self.target(p)]
        plan = m.preview('vm', 'demo', True)
        lock = self.ctx['state_dir'] / '.vm-lifecycle.lock'
        lock.touch(mode=0o600)
        with lock.open() as handle:
            fcntl.flock(handle, fcntl.LOCK_EX)
            with self.assertRaisesRegex(m.Problem, '启动|停止|操作'):
                m.apply('vm', 'demo', True, plan)


if __name__ == '__main__':
    unittest.main()
