"""Panel status must work with an already deployed, older ctl.sh."""
import importlib.util
import json
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch


spec = importlib.util.spec_from_file_location("residual_panel", Path(__file__).resolve().parents[1] / "host/status-panel.py")
panel = importlib.util.module_from_spec(spec)
spec.loader.exec_module(panel)


class ResidualStopTest(unittest.TestCase):
    def test_flag_is_instance_local_and_independent_of_collector_version(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            other = root / "other"
            other.mkdir()
            marker = root / ".tunnel-enabled"
            legacy = {"checks": {"vm": {"status": "stopped"}}}
            result = subprocess.CompletedProcess([], 0, stdout=json.dumps(legacy))

            def status(directory):
                controller = panel.create_panel(directory, writable=True, host_files=directory)
                with patch.object(panel.subprocess, "run", return_value=result) as run:
                    code, payload = controller.dispatch("/api/status", authorized=True)
                self.assertEqual(code, 200)
                self.assertEqual(run.call_args.args[0], (directory / "ctl.sh", "status", "--json"))
                self.assertEqual(payload["checks"], legacy["checks"])
                return payload["panel"]["tunnel_enabled"]

            marker.touch()
            self.assertIs(status(root), True)
            self.assertIs(status(other), False)
            marker.unlink()
            self.assertIs(status(root), False)
            marker.symlink_to(root / "missing")
            self.assertIs(status(root), True)
            with patch.object(Path, "lstat", side_effect=PermissionError):
                self.assertIsNone(status(root))


if __name__ == "__main__":
    unittest.main()
