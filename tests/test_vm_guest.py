"""Regression checks for managed VM ownership, first boot and private input boundaries."""

import gzip
import io
import json
import os
from pathlib import Path
import shlex
import shutil
import socket
from types import SimpleNamespace
import subprocess
import sys
import tarfile
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from vmsetup import ActionRequired, guest
from vmsetup.guest_assets import GuestError


FIXTURE_VALUE = "fixture-value-do-not-print"
BINDING = "0123456789abcdef" * 4


def request(**changes):
    return {
        "env": "demo-vm", "subscription": "fixture", "node": "fixture",
        "landing": dict(type="http", server="203.0.113.21", port=443, username="fixture", password=FIXTURE_VALUE),
        "egress_ip": "198.51.100.14", "timezone": "Etc/UTC",
        **changes,
    }


class GuestTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.use(tempfile.TemporaryDirectory())).resolve()
        self.home = self.root / "home"
        self.home.mkdir()
        (self.root / "envs").mkdir()
        self.use(patch.object(guest, "ROOT", self.root))
        self.use(patch.object(Path, "home", return_value=self.home))
        self.use(patch.object(guest, "offline_landing"))
        self.port_free = guest._port_free
        self.use(patch.object(guest, "_port_free", return_value=True))
        self.use(patch.object(guest.os, "getuid", return_value=self.home.stat().st_uid))

    def use(self, context):
        self.addCleanup(context.__exit__, None, None, None)
        return context.__enter__()

    def fake_assets(self):
        self.use(patch.object(guest.platform, "system", return_value="Darwin"))
        self.use(patch.object(guest.platform, "machine", return_value="arm64"))
        if self.home.stat().st_uid < 100:
            self.skipTest("requires an ordinary user")
        self.use(patch.object(guest.assets, "lima_binary", return_value=self.home / "limactl"))
        self.use(patch.object(guest.assets, "run", return_value=SimpleNamespace(returncode=113)))
        def cache(cache_dir, name, _, report):
            checksum = guest.assets.RELEASES[name][1]
            file = cache_dir / f"{name}-{checksum}"
            if name == "mihomo":
                file.write_bytes(gzip.compress(b"\x7fELF\x02\x01" + bytes(12) + b"\xb7\x00"))
            return file, checksum
        return self.use(patch.object(guest.assets, "cached_asset", side_effect=cache))

    def test_preview_is_read_only_and_reports_same_name_conflicts(self):
        path = self.home / "unavailable.tar.gz"
        config = request(assets={"orca": {"path": str(path), "sha256": "a" * 64}})
        with self.assertRaisesRegex(GuestError, "orca 材料不存在"):
            guest.preview(config, 7897)
        config = request()
        plan = guest.preview(config, 7897)
        self.assertEqual(plan["instance"], "new")
        self.assertFalse(plan["requires_maintenance"])
        self.assertEqual(len(set(plan["ports"].values())), 3)
        self.assertEqual(list(self.home.iterdir()), [])
        self.assertEqual(list((self.root / "envs").iterdir()), [])
        (self.home / ".lima/demo-vm").mkdir(parents=True)
        with self.assertRaisesRegex(GuestError, "同名实例"):
            guest.preview(config, 7897)
        self.assertEqual(list(self.home.iterdir()), [self.home / ".lima"])

    def test_secondary_hop_options_cannot_override_the_dialer(self):
        value = request()["landing"]
        for changes in ({"dialer-proxy": "DIRECT"}, {"tun": {"enable": False}}, {"server": "127.0.0.1"}):
            with self.subTest(changes=changes), self.assertRaises(GuestError):
                guest.validate_request(request(landing={**value, **changes}))
        ctx = guest._context(request(), 8888)
        details = json.loads(guest._proxy_config(ctx))
        self.assertEqual(details["proxies"][0]["port"], guest.TUNNEL_PORT)
        self.assertEqual(details["proxies"][1]["dialer-proxy"], "asvm-first-hop")
        self.assertEqual(details["rules"], ["MATCH,asvm-landing"])
        self.assertEqual(details["dns"]["nameserver"], ["https://1.1.1.1/dns-query#asvm-landing"])

    def test_ports_are_rechecked_under_the_allocation_lock(self):
        cache = self.fake_assets()
        plan = guest.preview(request(), 7897)
        stolen = plan["ports"]["SSH_LOCAL_PORT"]
        original = cache.side_effect
        def unavailable_after_download(*args):
            value = original(*args)
            guest._port_free.side_effect = lambda port: port != stolen
            return value
        cache.side_effect = unavailable_after_download
        with self.assertRaisesRegex(ActionRequired, "重新预览"):
            guest.prepare(request(_first_hop_sha256=BINDING), 7897, expected_preview=plan)
        self.assertEqual(list((self.root / "envs").iterdir()), [])

    def test_port_check_allows_immediate_reuse_after_close(self):
        with socket.socket() as listener:
            listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            listener.bind(("127.0.0.1", 0))
            listener.listen(1)
            port = listener.getsockname()[1]
            self.assertFalse(self.port_free(port))
            with socket.create_connection(listener.getsockname(), timeout=2) as client:
                connection, _ = listener.accept()
                connection.close()
                self.assertEqual(client.recv(1), b"")
        self.assertTrue(self.port_free(port))

    def test_prepare_create_and_resume_preserve_disk_and_separate_ips(self):
        self.fake_assets()
        shutil.copytree(guest.TEMPLATES.parent / "host", self.root / "host")
        calls = []
        def lima(ctx, command, *args, **_):
            calls.append(command)
            if command == "create":
                ctx["instance"].mkdir(mode=0o700)
                (ctx["instance"] / "lima.yaml").write_bytes(ctx["yaml"])
                (ctx["instance"] / "disk").write_bytes(b"old disk")
            if command == "list":
                return b"Stopped"
            if command == "template":
                Path(args[-1]).write_bytes(ctx["yaml"])
            return b""
        self.use(patch.object(guest, "_lima", side_effect=lima))
        ctl = self.use(patch.object(guest, "_ctl"))
        outcomes = iter([1, 0, 0, 0])
        def deploy_control(ctx, *, diff):
            if not diff:
                (ctx["state_dir"] / "env.sh").write_bytes(ctx["profile"])
                for file in guest.control_paths(ctx):
                    file.parent.mkdir(parents=True, exist_ok=True)
                    if file.name in guest.CONTROLS:
                        file.write_bytes((self.root / "host" / file.name).read_bytes())
                    else:
                        file.write_bytes(guest._render("launchd/" + file.name.split(".")[-2] + ".plist.tmpl",
                            dict(ENV_NAME=ctx["name"], STATE_DIR=ctx["state_dir"], LIMA_BIN=ctx["wrapper"],
                                 LIMA_BIN_DIR=ctx["wrapper"].parent, LIMA_HOME=ctx["lima_home"], LIMA_INSTANCE=ctx["name"])).encode())
            return next(outcomes)
        deploy = self.use(patch.object(guest, "_deploy", side_effect=deploy_control))
        project = self.root / "a path with spaces"
        project.mkdir()
        cfg = request(mounts=[str(project)])
        plan = guest.preview(cfg, 7897)
        ctx = guest.prepare({**cfg, "_first_hop_sha256": BINDING}, 7897, expected_preview=plan)
        self.assertEqual(ctx["ports"], plan["ports"])
        guest.create(ctx)
        shell = ctx["profile_path"].read_text()
        self.assertIn("LANDING_IP=203.0.113.21\n", shell)
        self.assertIn("EGRESS_IP=198.51.100.14\n", shell)
        self.assertIn(f"FIRST_HOP_SHA256={BINDING}\n", shell)
        self.assertEqual(ctx["profile_path"].stat().st_mode & 0o777, 0o600)
        self.assertNotIn("fixture-value", shell + ctx["source"].read_text())
        self.assertIn("writable: false", ctx["source"].read_text())
        self.assertEqual([call.kwargs["diff"] for call in deploy.mock_calls], [True, False, True])
        self.assertEqual(ctl.call_args.args[1], ["vm-start"])
        for file in [*guest.control_paths(ctx), ctx["state_dir"] / "env.sh", ctx["wrapper"],
                     ctx["state_dir"] / "pair-orca", ctx["state_dir"] / ".drain-notified-date"]:
            old = file.read_bytes() if file.exists() else None
            file.write_bytes(b"personal")
            with self.subTest(path=file.name), self.assertRaises(GuestError):
                guest.preview(cfg, 7897)
            with self.assertRaises(GuestError):
                guest.create(ctx)
            self.assertEqual(file.read_bytes(), b"personal")
            if old is None:
                file.unlink()
            else:
                file.write_bytes(old)
        owner = json.loads(ctx["marker"].read_bytes())
        owner["pending_controls"] = owner.pop("controls")
        guest._save_owner(ctx, owner)
        existing = guest.preview(cfg, 7897)
        self.assertEqual(existing["instance"], "existing")
        self.assertEqual(existing["ports"], plan["ports"])
        automatic = request(source_digest=BINDING, _first_hop_sha256=BINDING)
        self.assertEqual(guest.preview(automatic, 7897), existing)
        retry = guest.prepare(automatic, 7897, expected_preview=existing)
        self.assertEqual(retry["mounts"], [str(project)])
        guest.create(retry)
        self.assertIn("controls", json.loads(ctx["marker"].read_bytes()))
        self.assertNotIn("pending_controls", json.loads(ctx["marker"].read_bytes()))
        self.assertEqual(calls.count("create"), 1)
        self.assertIn(f"FIRST_HOP_SHA256={BINDING}\n", (ctx["state_dir"] / "env.sh").read_text())
        self.assertEqual((ctx["instance"] / "disk").read_bytes(), b"old disk")
        self.assertTrue(guest.preview(cfg, 7898)["requires_maintenance"])
        owner = json.loads(ctx["marker"].read_bytes())
        owner["proxy_fingerprint"] = guest._proxy_fingerprint(ctx)
        guest._save_owner(ctx, owner)
        changed = {**cfg, "landing": dict(cfg["landing"], password="new-" + FIXTURE_VALUE)}
        self.assertTrue(guest.preview(changed, 7897)["requires_maintenance"])
        self.assertNotIn("fixture-value", ctx["marker"].read_text())
        (ctx["instance"] / "lima.yaml").write_bytes(b"changed")
        with self.assertRaisesRegex(GuestError, "差异"):
            guest.preview(cfg, 7897)

    def test_exit_tls_and_timeout_retries_keep_certificate_checks(self):
        ctx = dict(instance=self.home,name="demo",env={})
        for code, attempts, reason in ((35,3,"TLS"), (28,3,"超时"), (60,1,"证书")):
            with patch.object(guest,"_firewall_gate"), patch.object(guest.time,"sleep"), \
                    patch.object(subprocess,"run",return_value=subprocess.CompletedProcess([],code,b"",b"")) as run:
                with self.assertRaisesRegex(GuestError,reason):
                    guest.verify_egress(ctx)
                self.assertEqual(run.call_count, attempts)
                command = run.call_args.args[0][-1]
                self.assertNotIn("insecure",command)
                self.assertNotIn(" -k",command)

    def test_firewall_and_egress_are_required_before_installing_apps(self):
        ctx = guest._context(request(), 7897)
        with patch.object(guest, "verify_egress", side_effect=GuestError("出口不匹配")), patch.object(guest, "_put") as put:
            with self.assertRaisesRegex(GuestError, "出口不匹配"):
                guest.apps(ctx)
            put.assert_not_called()
        with patch.object(guest, "_firewall_gate") as firewall, patch.object(guest, "_ssh") as ssh:
            ssh.return_value = SimpleNamespace(returncode=0, stdout=b'{"ip":"198.51.100.14","timezone":"Etc/UTC"}')
            self.assertEqual(guest.verify_egress(ctx), {"status": "pass"})
            firewall.assert_called_once_with(ctx)
            ssh.return_value.stdout = b'{"ip":"203.0.113.21","timezone":"Etc/UTC"}'
            with self.assertRaisesRegex(GuestError, "与预期不符"):
                guest.verify_egress(ctx)

    def test_landing_is_transferred_in_stdin_and_guest_shell_is_valid(self):
        with patch.object(guest, "_ssh") as ssh:
            guest._put({}, "proxy.json", b"fixture-value-do-not-print")
            command = ssh.call_args.args[1]
            self.assertNotIn("fixture-value", command)
            self.assertEqual(ssh.call_args.kwargs["input"], b"fixture-value-do-not-print")
            argv = shlex.split(command)
            syntax = subprocess.run(["/bin/sh", "-n", "-c", argv[-1]], capture_output=True)
            self.assertEqual(syntax.returncode, 0, syntax.stderr.decode())
            self.assertIn('cat >"$tmp"', argv[-1])

    def test_host_asset_retries_resumes_and_only_publishes_verified_bytes(self):
        data = b"x" * 8192 + b"complete"
        expected = guest.assets.digest(data)
        target = self.home / f"image-{expected}"
        partial = target.with_suffix(".part")
        attempts = []
        progress = []
        launch = subprocess.Popen
        def curl(args, **kwargs):
            self.assertEqual(args[:2], ["/usr/bin/curl", "-q"])
            for option in ("--speed-limit", "--speed-time", "--max-time", "--noproxy", "--proto-redir"):
                self.assertIn(option, args)
            offset = int(args[args.index("--continue-at")+1]) if "--continue-at" in args else 0
            attempts.append(offset)
            self.assertFalse(target.exists())
            code, chunk = replies.pop(0)
            return launch([sys.executable, "-c", f"import os;os.write(1,{chunk!r});exit({code})"], **kwargs)

        with patch.dict(guest.assets.RELEASES, image=("https://fixture.invalid/image", expected)), \
                patch.object(subprocess, "Popen", side_effect=curl):
            replies = [(28, data[:8192]), (28, b""), (28, b"")]
            with self.assertRaises(GuestError):
                guest.assets.cached_asset(self.home, "image", {}, progress.append)
            self.assertEqual(attempts, [0,8192,8192])
            self.assertEqual(partial.read_bytes(), data[:8192])
            self.assertIn("8 KiB", progress[-1])
            replies = [(0, data[8192:])]
            self.assertEqual(guest.assets.cached_asset(self.home, "image", {}), (target, expected))
            self.assertEqual(attempts[-1], 8192)
            self.assertEqual(target.read_bytes(), data)
            self.assertFalse(partial.exists())
            target.rename(partial)
            partial.write_bytes(b"bad")
            replies = [(33,b""),(0,b"corrupt"),(0,data)]
            guest.assets.cached_asset(self.home, "image", {})
            self.assertEqual(attempts[-3:], [3,0,0])
            self.assertEqual(target.read_bytes(), data)
            target.unlink()
            partial.symlink_to(self.home / "unrelated")
            with self.assertRaises(GuestError):
                guest.assets.cached_asset(self.home, "image", {})
            self.assertFalse(partial.exists())

    def test_bad_cache_replaced_only_from_verified_local_package(self):
        source = self.home / "package"
        source.write_bytes(b"correct")
        expected = guest.assets.file_digest(source)
        target = self.home / f"mihomo-{expected}"
        target.write_bytes(b"corrupt")
        local = {"mihomo": (source, expected)}
        with patch.object(subprocess, "Popen", side_effect=AssertionError):
            source.write_bytes(b"changed")
            with self.assertRaisesRegex(GuestError, "SHA-256"):
                guest.assets.cached_asset(self.home, "mihomo", local)
            self.assertEqual(target.read_bytes(), b"corrupt")
            source.write_bytes(b"correct")
            guest.assets.cached_asset(self.home, "mihomo", local)
            self.assertEqual(target.read_bytes(), b"correct")
            self.assertEqual(target.stat().st_mode & 0o777, 0o600)

    def test_assets_reject_digest_mismatch_without_revealing_path(self):
        asset = self.home / "fixture-value-do-not-print"
        asset.write_bytes(b"test")
        with self.assertRaises(GuestError) as error:
            guest.assets.local_assets({"mihomo": {"path": str(asset), "sha256": "0" * 64}})
        self.assertNotIn(asset.name, str(error.exception))

    def test_mounts_reject_agent_data_roots_children_and_symlink_targets(self):
        project = self.home / "Projects/sample"
        project.mkdir(parents=True)
        actual = self.root / "agent-data"
        actual.mkdir()
        rejected = []
        for name in (".claude", ".codex"):
            physical = actual / name.removeprefix(".")
            (physical / "sessions").mkdir(parents=True)
            alias = self.home / name
            alias.symlink_to(physical, target_is_directory=True)
            outside_alias = self.root / (physical.name + "-alias")
            outside_alias.symlink_to(physical / "sessions", target_is_directory=True)
            rejected.extend([alias, alias / "sessions", outside_alias, physical, physical / "sessions", actual])
        rejected.append(self.home)
        alternate = Path("/System/Volumes/Data") / actual.relative_to("/")
        if alternate.is_dir() and alternate.samefile(actual):
            rejected.extend([alternate, alternate / "claude/sessions", alternate / "codex"])
        for path in rejected:
            with self.subTest(path=path), self.assertRaisesRegex(GuestError, "敏感目录"):
                guest.preview(request(mounts=[str(path)]), 7897)
        self.assertEqual(guest._mounts([str(project)], self.home), [str(project)])

    def test_prepare_rejects_invalid_internal_binding_before_writes(self):
        cache = self.fake_assets()
        for binding in (None, "a" * 63, "A" * 64, "g" * 64, 10):
            with self.subTest(binding=binding), self.assertRaisesRegex(GuestError, "首跳绑定"):
                guest.prepare(request(_first_hop_sha256=binding), 7897)
        cache.assert_not_called()
        self.assertEqual(list(self.home.iterdir()), [])

    def test_create_rejects_mount_retargeted_after_prepare(self):
        self.fake_assets()
        self.use(patch.object(guest, "_lima"))
        project = self.root / "initial-project"
        project.mkdir()
        config = request(mounts=[str(project)], _first_hop_sha256=BINDING)
        ctx = guest.prepare(config, 7897, expected_preview=guest.preview(config, 7897))
        moved = self.root / "moved-project"
        project.rename(moved)
        project.symlink_to(moved, target_is_directory=True)
        with self.assertRaisesRegex(ActionRequired, "目录发生变化"):
            guest.create(ctx)
        self.assertFalse(ctx["instance"].exists())

    def test_rendered_no_vnc_listener_and_guest_probe_use_reserved_port(self):
        plan = guest.preview(request(), 7897)
        ctx = {**guest._context(request(), 7897), "ports": plan["ports"]}
        port = ctx["ports"]["BROWSER_VNC_PORT"]
        script = guest._browser_script(ctx)
        self.assertIn(f"websockify --web=/usr/share/novnc 127.0.0.1:{port} 127.0.0.1:5901", script)
        self.assertIn(f"http://127.0.0.1:{port}/vnc.html", script)
        self.assertIn(f"sport = :{port}", script)
        with patch.object(guest, "_ssh", return_value=SimpleNamespace(stdout=b"active")) as ssh:
            guest._browser_session(ctx)
        self.assertIn(f"http://127.0.0.1:{port}/vnc.html", ssh.call_args.args[1])

    def test_install_progress_stream_is_live_bounded_and_redacted(self):
        ctx = dict(env=os.environ.copy(), assets={}, guest_uid=1000, instance=self.home, name="demo")
        receipt = self.home / "receipt"
        updates = []
        def report(text):
            updates.append(text)
            if "128,348,160" in text:
                receipt.touch()
        script = f"""import time,sys
from pathlib import Path
sys.stdin.read()
print("download 1 128348160",flush=True)
print("{FIXTURE_VALUE}",flush=True)
for _ in range(70):
    if Path({str(receipt)!r}).exists(): break
    time.sleep(0.05)
else: sys.exit(1)
print("verify",flush=True)
print("install",flush=True)
"""
        with patch.object(guest,"_ssh_args",return_value=[sys.executable,"-c",script]):
            guest._install_app(ctx,"orca",report)
        self.assertNotIn(FIXTURE_VALUE,str(updates))
        self.assertEqual(sum("128,348,160" in text for text in updates),1)
        self.assertIn("SHA-256",updates[-2])
        self.assertIn("安装",updates[-1])
        for code, reason in ((80,"下载"),(81,"SHA-256"),(82,"停滞"),(1,"安装"),(255,"SSH")):
            with patch.object(guest.assets,"run_install",return_value=code), self.assertRaisesRegex(GuestError,reason):
                guest._install_app(ctx,"claude",report)
        with self.assertRaisesRegex(GuestError,"超时"):
            guest.assets.run_install(["/bin/sleep","5"],b"",ctx["env"],report,timeout=0.1)

    def test_interrupted_claude_and_orca_downloads_retry_and_publish_verified_file(self):
        curl_bin = self.root / "bin"
        curl_bin.mkdir()
        def tool(name, body):
            file = curl_bin / name
            file.write_text(f"#!{sys.executable}\n" + body)
            file.chmod(0o700)
        tool("curl", """import os, sys
from pathlib import Path
calls = Path(os.environ["CURL_CALLS"])
count = int(calls.read_text()) if calls.exists() else 0
calls.write_text(str(count + 1))
output = Path(sys.argv[sys.argv.index("-o") + 1])
package = Path(os.environ["FIXTURE_DOWNLOAD"]).read_bytes()
assert "--speed-limit" in sys.argv and "--speed-time" in sys.argv
assert "--insecure" not in sys.argv and "-k" not in sys.argv
assert sys.argv[sys.argv.index("--proto-redir") + 1] == "=https"
resume = "--continue-at" in sys.argv
if os.environ.get("BAD_SHA"):
    output.write_bytes(b"invalid")
    sys.exit(0)
if count < 3:
    assert resume == bool(count)
    output.write_bytes(package[:9])
    sys.exit(28)
if count == 3:
    assert resume and output.read_bytes() == package[:9]
    if os.environ.get("REFUSE_RANGE"):
        sys.exit(33)
    with output.open("ab") as handle:
        handle.write(package[9:])
else:
    assert not resume
    output.write_bytes(package)
""")
        tool("sha256sum", """import hashlib, sys
from pathlib import Path
expected, filename = sys.stdin.read().split(maxsplit=1)
file = Path(filename.rstrip("\\n"))
sys.exit(0 if file.is_file() and hashlib.sha256(file.read_bytes()).hexdigest() == expected else 1)
""")
        tool("mv", """import os, sys
args = [arg for arg in sys.argv[1:] if arg not in ("-T", "-f")]
os.rename(*args)
""")

        template = (guest.TEMPLATES / "guest/managed/apps-install.sh.tmpl").read_text()
        for app, cache_name in (("claude", "claude"), ("orca", "orca.tar.gz")):
            with self.subTest(app=app):
                incoming = self.root / app
                incoming.mkdir()
                package = self.root / f"{app}-fixture"
                cli = b"\x7fELF\x02\x01" + bytes(12) + b"\xb7\x00"
                if app == "claude":
                    package.write_bytes(cli)
                else:
                    with tarfile.open(package, "w:gz") as archive:
                        for name, body, mode in (("bin/orca-ide", cli, 0o755), ("VERSION", b"fixture", 0o644)):
                            entry = tarfile.TarInfo(f"server/{name}")
                            entry.size, entry.mode = len(body), mode
                            archive.addfile(entry, io.BytesIO(body))
                digest = guest.assets.digest(package.read_bytes())
                target = self.root / "installed-cli" if app == "claude" else self.root / "opt" / digest / "bin/orca-ide"
                script = (template.replace("__INCOMING__", shlex.quote(str(incoming)))
                          .replace("/usr/local/bin/claude", str(self.root / "installed-cli"))
                          .replace("/opt/asvm-orca", str(self.root / "opt"))
                          .replace("  rm -f orca.tar.gz\n", "  rm -f orca.tar.gz\n  return 0\n")
                          .replace(f"__{app.upper()}_URL__", "https://fixture.invalid/package")
                          .replace(f"__{app.upper()}_SHA__", digest))
                calls = self.root / f"{app}-calls"
                env = {**os.environ, "PATH": f"{curl_bin}:{Path(sys.executable).parent}:/usr/bin:/bin",
                       "CURL_CALLS": str(calls), "FIXTURE_DOWNLOAD": str(package)}
                cache = incoming / cache_name
                cache.write_bytes(b"truncated previous cache")
                command = ["/bin/sh", "-s", "--", app]
                first = subprocess.run(command, input=script, text=True, capture_output=True, env=env)
                self.assertEqual(first.returncode, 82, first.stderr)
                self.assertIn("download 3 9", first.stdout)
                self.assertFalse(target.exists())
                self.assertEqual(cache.read_bytes(), b"truncated previous cache")
                self.assertEqual((incoming / ("." + cache_name + "." + digest + ".part")).read_bytes(), package.read_bytes()[:9])
                if app == "orca":
                    env["REFUSE_RANGE"] = "1"
                second = subprocess.run(command, input=script, text=True, capture_output=True, env=env)
                self.assertEqual(second.returncode, 0, second.stderr)
                self.assertEqual(target.read_bytes(), cli)
                before = target.stat()
                rerun = subprocess.run(command, input=script, text=True, capture_output=True, env=env)
                self.assertEqual(rerun.returncode, 0, rerun.stderr)
                self.assertEqual(target.stat().st_ino, before.st_ino)
                self.assertEqual(calls.read_text(), "5" if app == "orca" else "4")
                self.assertFalse(any(incoming.glob("*.part")))
                if app == "claude":
                    target.unlink()
                    failed = subprocess.run(command, input=script, text=True, capture_output=True, env=dict(env, BAD_SHA="1"))
                    self.assertEqual(failed.returncode, 81, failed.stderr)
                    self.assertFalse(target.exists())
                    self.assertFalse(cache.exists())
                    partial = incoming / ("." + cache_name + "." + digest + ".part")
                    partial.unlink()
                    partial.symlink_to(package)
                    blocked = subprocess.run(command, input=script, text=True, capture_output=True, env=env)
                    self.assertEqual(blocked.returncode, 83)
                    self.assertEqual(package.read_bytes(), cli)
                    partial.unlink()
                    offline = script.replace("https://fixture.invalid/package", "")
                    cache.write_bytes(b"bad")
                    self.assertEqual(subprocess.run(command, input=offline, text=True, capture_output=True, env=env).returncode, 81)
                    cache.write_bytes(cli)
                    self.assertEqual(subprocess.run(command, input=offline, text=True, capture_output=True, env=env).returncode, 0)
                    self.assertEqual(target.read_bytes(),cli)
                    self.assertEqual(calls.read_text(), "7")


if __name__ == "__main__":
    unittest.main()
