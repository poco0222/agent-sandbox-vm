"""Exercise the dependency installer without using host applications or the network."""

from contextlib import redirect_stderr, redirect_stdout
import hashlib
import io
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import dependencies as deps


class DependencyTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        self.apps = root / "Applications"
        settings = {"HOME": str(root), "PATH": str(root / "bin"),
                    "ASVM_APPLICATIONS_DIR": str(self.apps)}
        stub = (deps.DOWNLOADS[deps.CLI][0], hashlib.sha256(b"fixture").hexdigest())
        for guard in (patch.dict(os.environ, settings, clear=True),
                      patch.dict(deps.DOWNLOADS, {deps.CLI: stub}),
                      patch.object(deps.platform, "system", return_value="Darwin"),
                      patch.object(deps.platform, "machine", return_value="arm64"),
                      patch.object(os, "geteuid", return_value=501)):
            guard.start()
            self.addCleanup(guard.stop)

    def run_main(self, args):
        with redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
            return deps.main(args)

    def make_executable(self, path):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"fixture")
        path.chmod(0o700)

    def test_preview_and_noninteractive_missing_only_report(self):
        with patch.object(deps, "install", side_effect=AssertionError), patch.object(sys.stdin, "isatty", return_value=False):
            self.assertEqual(self.run_main(["--dry-run"]), 0)
            self.assertEqual(self.run_main([]), 1)
        self.assertEqual(list(Path.home().iterdir()), [])

    def test_existing_dependencies_need_no_process_or_input(self):
        for relative in deps.APP_EXECUTABLES.values():
            self.make_executable(self.apps / relative)
        self.make_executable(Path.home() / ".local/bin/claude")
        with patch.object(deps.subprocess, "run", side_effect=AssertionError), patch("builtins.input", side_effect=AssertionError):
            self.assertEqual(self.run_main([]), 0)

    def test_exact_version_selection_and_override(self):
        old = Path.home() / "DevTools/cli/claude-code/bin/claude"
        other = Path.home() / "bin/claude"
        self.make_executable(old)
        self.make_executable(other)
        self.assertNotEqual(old, deps.cli_destination())
        for version in ("2.1.331", "2.1.341"):
            other.write_text(version)
            self.assertEqual(deps.resolve_cli(), str(old.resolve()))
            with patch.dict(os.environ, {"CLAUDE_BIN": str(other)}):
                self.assertFalse(deps.installed(deps.CLI))
                with self.assertRaisesRegex(ValueError, "CLAUDE_BIN"):
                    deps.install(deps.CLI)
        old.write_text("2.1.341")
        self.assertFalse(deps.installed(deps.CLI))
        self.make_executable(deps.cli_destination())
        self.assertEqual(deps.resolve_cli(), str(deps.cli_destination().resolve()))
        self.assertEqual(old.read_text(), "2.1.341")

    def test_cli_only_publishes_verified_binary(self):
        dest = deps.cli_destination()
        def fake_fetch(name, path):
            self.assertEqual(name, deps.CLI)
            path.write_bytes(b"fixture binary")
        with patch.object(deps, "fetch", side_effect=fake_fetch), patch.object(deps.subprocess, "run") as sign:
            sign.side_effect = OSError("invalid signature")
            with self.assertRaises(OSError):
                deps.install(deps.CLI)
            self.assertFalse(dest.exists())
            sign.side_effect = None
            deps.install(deps.CLI)
            self.assertEqual(dest.read_bytes(), b"fixture binary")
            with self.assertRaises(ValueError):
                deps.install(deps.CLI)
        with self.assertRaisesRegex(ValueError, "SHA-256"):
            deps.verify_digest(dest, "0" * 64)

    def test_wrong_cli_override_blocks_install(self):
        with patch.dict(os.environ, {"CLAUDE_BIN": "/does-not-exist/claude"}):
            self.assertFalse(deps.installed(deps.CLI))
            with self.assertRaisesRegex(ValueError, "CLAUDE_BIN"):
                deps.install(deps.CLI)
        self.assertFalse(deps.cli_destination().exists())

    def test_cli_does_not_write_through_redirected_directory(self):
        other = Path.home() / "other"
        other.mkdir()
        (Path.home() / "DevTools").symlink_to(other, target_is_directory=True)
        with patch.object(deps, "fetch", side_effect=AssertionError):
            with self.assertRaisesRegex(ValueError, "安装路径"):
                deps.install(deps.CLI)
        self.assertEqual(list(other.iterdir()), [])

    def test_gui_installer_requires_consent_and_can_resume(self):
        with patch.object(sys.stdin, "isatty", return_value=True):
            with patch("builtins.input", return_value=""), patch.object(deps, "install", side_effect=AssertionError):
                self.assertEqual(self.run_main([]), 1)
            calls = []
            def prepare(name):
                calls.append(name)
                if name in deps.APP_EXECUTABLES:
                    self.make_executable(self.apps / deps.APP_EXECUTABLES[name])
                else:
                    self.make_executable(deps.cli_destination())
            with patch("builtins.input", return_value="y"), patch.object(deps, "install", side_effect=prepare):
                self.assertEqual(self.run_main([]), 0)
                self.assertEqual(self.run_main([]), 0)
            self.assertEqual(calls, [deps.CHROME, deps.CLASH, deps.CLI])

    def test_bad_disk_image_is_never_opened(self):
        with patch.object(deps, "fetch", side_effect=ValueError("SHA-256")), patch.object(deps.subprocess, "run") as run:
            with self.assertRaisesRegex(ValueError, "SHA-256"):
                deps.install(deps.CLASH)
            run.assert_not_called()


if __name__ == "__main__":
    unittest.main()
