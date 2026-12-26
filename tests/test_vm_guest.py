"""Regression checks for managed VM ownership, first boot and private input boundaries."""

import gzip
import json
import os
from pathlib import Path
import shlex
import shutil
import socket
from types import SimpleNamespace
import subprocess
import sys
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

    def test_wrong_offline_cli_cannot_self_certify(self):
        path = self.home / "offline"
        path.write_bytes(b"2.1.341")
        asset = {"claude": {"path": str(path), "sha256": guest.assets.digest(path.read_bytes())}}
        for verify in (False, True):
            with self.assertRaisesRegex(GuestError, "2.1.332"):
                guest.assets.local_assets(asset, verify=verify)
        asset["claude"]["sha256"] = guest.assets.CLAUDE_SHA256
        with self.assertRaisesRegex(GuestError, "SHA-256"):
            guest.assets.local_assets(asset)

    def test_preview_is_read_only_and_reports_same_name_conflicts(self):
        path = self.home / "unavailable.tar.gz"
        config = request(assets={"claude": {"path": str(path), "sha256": guest.assets.CLAUDE_SHA256}})
        with self.assertRaisesRegex(GuestError, "claude 材料不存在"):
            guest.preview(config, 7897)
        config = request()
        plan = guest.preview(config, 7897)
        self.assertEqual(plan["instance"], "new")
        self.assertFalse(plan["requires_maintenance"])
        self.assertEqual(set(plan["ports"]), {"SSH_LOCAL_PORT", "BROWSER_VNC_PORT"})
        self.assertEqual(len(set(plan["ports"].values())), 2)
        self.assertNotIn("orca", guest.assets.RELEASES)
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

    def test_two_new_guests_and_early_retry_have_independent_ownership(self):
        self.fake_assets()
        self.use(patch.object(guest, "_lima", return_value=b""))
        cfg = request(create=True, _first_hop_sha256=BINDING)
        first = guest.prepare(cfg, 7897)
        saved = {path:path.read_bytes() for path in (first["marker"], first["source"], first["wrapper"])}
        self.assertFalse(first["instance"].exists())
        with self.assertRaisesRegex(GuestError, "同名"):
            guest.preview(cfg, 7897)
        self.assertEqual(guest.preview(dict(cfg, create=False), 7897)["ports"], first["ports"])
        other = guest.prepare(dict(cfg, env="other"), 7897)
        self.assertTrue(set(first["ports"].values()).isdisjoint(other["ports"].values()))
        first["instance"].mkdir(mode=0o700)
        with self.assertRaisesRegex(GuestError, "同名磁盘"):
            guest.create(first)
        for path, data in saved.items():
            self.assertEqual(path.read_bytes(), data)

    def test_new_vm_preserves_incomplete_owner_and_legacy_ports(self):
        plan = guest.preview(request(create=True), 7897)
        ssh = plan["ports"]["SSH_LOCAL_PORT"]
        directory = self.home / "DevTools/state/other-directory"
        directory.mkdir(mode=0o700, parents=True)
        config = directory / "env.sh"
        config.write_text(f'ENV_NAME=legacy\nSTATE_DIR={directory}\nLIMA_BIN=/fake/bin/limactl\n'
                          f'LIMA_HOME=/fake/lima\nLIMA_INSTANCE=legacy\nSSH_LOCAL_PORT={ssh}\n'
                          'ORCA_PORT=23456\nBROWSER_VNC_PORT=23457\nHOST_PROXY_PORT=7897\n')
        config.chmod(0o600)
        (directory / "ctl.sh").touch(mode=0o700)
        self.assertNotIn(ssh, guest.preview(request(create=True), 7897)["ports"].values())
        for port in (ssh, 23456, 23457):
            with self.assertRaises(GuestError):
                guest.preview(request(create=True), port)
        with self.assertRaisesRegex(GuestError, "同名"):
            guest.preview(request(create=True, env="legacy"), 7897)
        profile = self.root / "envs/demo-vm"
        profile.mkdir(mode=0o700)
        marker = profile / ".asvm-owner.json"
        marker.write_text("{}")
        with self.assertRaisesRegex(GuestError, "同名"):
            guest.preview(request(create=True), 7897)
        self.assertEqual(marker.read_text(), "{}")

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

    def test_stopped_host_reference_reserves_vm_ports_even_when_socket_is_free(self):
        from native import environments
        plan = guest.preview(request(), 7897)
        stolen = plan['ports']['SSH_LOCAL_PORT']
        host = environments.managed(self.home, 'other')
        host.state.mkdir(mode=0o700, parents=True)
        claim = dict(name='other', port=stolen, external='2'*64, choice='1'*64, egress='203.0.113.1')
        host.owner.write_text(json.dumps(claim))
        host.owner.chmod(0o600)
        self.assertNotIn(stolen, guest.preview(request(),7897)['ports'].values())
        with self.assertRaisesRegex(GuestError, '首跳端口'):
            guest.preview(request(),stolen)
        del claim['external']
        host.owner.write_text(json.dumps(claim))
        with self.assertRaisesRegex(ActionRequired, '端口归属'):
            guest.preview(request(),7897)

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
        updates = []
        ctx = guest.prepare({**cfg, "_first_hop_sha256": BINDING}, 7897, expected_preview=plan, report=updates.append)
        self.assertIn("Ubuntu 镜像 · 复用缓存", updates[-1])
        self.assertEqual(ctx["ports"], plan["ports"])
        guest.create(ctx, updates.append)
        self.assertIn("已创建 VM 和磁盘", updates[-1])
        shell = ctx["profile_path"].read_text()
        self.assertIn("LANDING_IP=203.0.113.21\n", shell)
        self.assertIn("EGRESS_IP=198.51.100.14\n", shell)
        self.assertIn(f"FIRST_HOP_SHA256={BINDING}\n", shell)
        self.assertEqual(ctx["profile_path"].stat().st_mode & 0o777, 0o600)
        self.assertNotIn("fixture-value", shell + ctx["source"].read_text())
        self.assertIn("writable: false", ctx["source"].read_text())
        self.assertNotIn("ORCA", shell)
        self.assertNotIn("guestPort:", ctx["source"].read_text())
        self.assertNotIn("orca", guest._apps_script(ctx).lower())
        self.assertNotIn("fonts-noto-cjk", guest._apps_script(ctx))
        self.assertIn("fonts-liberation", guest._apps_script(ctx))
        self.assertIn("loginctl enable-linger reviewer", guest._apps_script(ctx))
        legacy = guest._yaml(dict(ctx, ports=dict(ctx["ports"], ORCA_PORT=23456)))
        self.assertEqual(legacy, ctx["source"].read_bytes().replace(
            b'portForwards:\n', b'portForwards:\n  - guestIP: "127.0.0.1"\n    guestPort: 23456\n'
            b'    hostIP: "127.0.0.1"\n    hostPort: 23456\n    proto: tcp\n'))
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
        guest.create(retry, updates.append)
        self.assertIn("已复用原 VM 和磁盘", updates[-1])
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
        # Rebinding an existing, non-default instance must never create or remount a VM.
        for client, binding in (("party", "b"*64), ("party", "c"*64), ("flclash", "d"*64)):
            rebound = dict(automatic, rebind=True, client=client, source_digest=binding, _first_hop_sha256=binding)
            rebound.pop("subscription")
            self.assertTrue(guest.preview(rebound, 7897)["requires_maintenance"])
            with self.assertRaises(ActionRequired):
                guest.prepare(rebound, 7897)
            rebound["maintenance"] = True
            updated = guest.prepare(rebound, 7897, expected_preview=dict(existing, requires_maintenance=True))
            self.assertEqual(updated["mounts"], [str(project)])
            ctl.reset_mock()
            outcomes = iter([1, 0, 0])
            guest.create(updated)
            self.assertEqual([call.args[1] for call in ctl.call_args_list], [["tunnel-stop"], ["vm-start"]])
            self.assertIn(f"FIRST_HOP_SHA256={binding}\n", (ctx["state_dir"] / "env.sh").read_text())
            self.assertEqual((ctx["instance"] / "disk").read_bytes(), b"old disk")
            self.assertEqual(calls.count("create"), 1)
        with self.assertRaisesRegex(GuestError, "原 VM"):
            guest.preview(dict(rebound, env="missing-vm"), 7897)
        owner = json.loads(ctx["marker"].read_bytes())
        # Old receipts must still validate the original source and live disk, including the extra port.
        owner["ports"]["ORCA_PORT"] = 23456
        owner["yaml_sha256"] = owner["live_yaml_sha256"] = guest.assets.digest(legacy)
        guest._save_owner(ctx, owner)
        ctx["source"].write_bytes(legacy)
        (ctx["instance"] / "lima.yaml").write_bytes(legacy)
        self.assertEqual(guest.preview(cfg, 7897)["ports"], plan["ports"])
        self.assertIn(23456, guest.reserved_ports())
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
        for name in (".claude", ".codex", ".claude-ny", ".CLAUDE-Work", ".claude-asvm-demo"):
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

    def test_old_mount_cannot_be_reused_after_becoming_an_account_directory(self):
        self.fake_assets()
        self.use(patch.object(guest, "_lima"))
        project = self.home / "Projects/sample"
        project.mkdir(parents=True)
        ctx = guest.prepare(request(_first_hop_sha256=BINDING, mounts=[str(project)]), 7897)
        (self.home / ".claude-ny").symlink_to(project, target_is_directory=True)
        with self.assertRaisesRegex(GuestError, "敏感目录"):
            guest.preview(request(source_digest=BINDING), 7897)
        with self.assertRaisesRegex(GuestError, "敏感目录"):
            guest.create(ctx)
        self.assertFalse(ctx["instance"].exists())

    def test_controls_resume_after_two_interrupted_upgrades(self):
        self.fake_assets()
        ctx = guest._paths("demo-vm")
        ctx["profile_dir"].mkdir(mode=0o700)
        ctx["state_dir"].mkdir(mode=0o700, parents=True)
        paths = guest.control_paths(ctx)
        for path in paths:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(b"original")
        digest = guest.assets.digest
        owner = {"controls": {path.name: digest(b"original") for path in paths}}
        guest._save_owner(ctx, owner)

        def deploy(ctx, *, diff):
            if not diff:
                if version != b"final":
                    paths[index].write_bytes(version)
                    raise GuestError("interrupted")
                for path in paths:
                    path.write_bytes(version)
            return 0

        self.use(patch.object(guest, "_deploy", side_effect=deploy))
        self.use(patch.object(guest, "control_digest", side_effect=lambda *_: digest(version)))
        for index, version in enumerate((b"first", b"second")):
            with self.assertRaisesRegex(GuestError, "interrupted"):
                guest.sync_controls(ctx, json.loads(ctx["marker"].read_bytes()))
        owner = json.loads(ctx["marker"].read_bytes())
        self.assertEqual(guest.check_owned(ctx, owner)[paths[0]], digest(b"first"))
        paths[0].write_bytes(b"unrecorded")
        with self.assertRaisesRegex(GuestError, "安装记录"):
            guest.sync_controls(ctx, owner)
        paths[0].write_bytes(b"first")
        version = b"final"
        guest.sync_controls(ctx, owner)
        saved = json.loads(ctx["marker"].read_bytes())
        self.assertEqual(saved, {"controls": {path.name: digest(version) for path in paths}})

    def test_controls_stay_managed_after_interrupted_restore(self):
        from vmsetup import maintenance, web

        self.fake_assets()
        ctx = guest._paths("demo-vm")
        ctx["profile_dir"].mkdir(mode=0o700)
        ctx["state_dir"].mkdir(mode=0o700, parents=True)
        paths = guest.control_paths(ctx)
        original = {path.name: guest.assets.digest(b"installed") for path in paths}
        guest._save_owner(ctx, {"controls": original})  # Uninstall retained only the receipt.
        server = SimpleNamespace(lock=web.threading.Lock(), early_jobs={}, job=None,
                                 status=lambda *_: dict(state="complete", readiness="unverified", login="unverified"))
        self.use(patch.object(web.instances, "discover", return_value=({}, {ctx["name"]})))

        def deploy(ctx, *, diff):
            if not diff:
                for path in paths[:count]:
                    path.parent.mkdir(parents=True, exist_ok=True)
                    path.write_bytes(version)
                if count < len(paths):
                    raise GuestError("interrupted")
            return 0

        self.use(patch.object(guest, "_deploy", side_effect=deploy))
        self.use(patch.object(guest, "control_digest", side_effect=lambda *_: guest.assets.digest(version)))
        for count, version in ((0, b"first"), (2, b"second")):
            with self.assertRaisesRegex(GuestError, "interrupted"):
                guest.sync_controls(ctx, json.loads(ctx["marker"].read_bytes()))
            self.assertTrue(maintenance.managed(ctx["name"]))
            rows = web.Server.list_instances(server)["instances"]
            self.assertEqual([(row["env"], row["managed"]) for row in rows], [(ctx["name"], True)])
            owner = json.loads(ctx["marker"].read_bytes())
            self.assertEqual(owner["controls"], original)
            guest.check_owned(ctx, owner)
            # A newer release's files are not authorized by this receipt.
            version = b"unreceipted"
            paths[-3].write_bytes(version)
            with self.assertRaisesRegex(GuestError, "安装记录"):
                guest.check_owned(ctx, owner)
            paths[-3].unlink()

        count, version = len(paths), b"final"
        guest.sync_controls(ctx, owner)
        self.assertTrue(maintenance.managed(ctx["name"]))
        self.assertEqual(json.loads(ctx["marker"].read_bytes()),
                         {"controls": {p.name: guest.assets.digest(version) for p in paths}})

    def test_published_lima_template_bytes(self):
        # v0.1.0 through v1.0.0 share the same managed template and boot firewall.
        ctx = dict(ports=dict(SSH_LOCAL_PORT=2222), guest_uid=501, timezone="Etc/UTC",
                   image=("/fixture/image", "a" * 64), mounts=["/Users/demo/Projects/example"])
        self.assertEqual(guest.assets.digest(guest._yaml(ctx)),
                         "e607f433309e21e585553fca0e67ba21419a0395929f7cd2a531e11b2d172e63")
        ctx["ports"]["ORCA_PORT"] = 23456
        self.assertEqual(guest.assets.digest(guest._yaml(ctx)),
                         "99896e2614f59de37b421d4f720db13db7243d7a2297bab8e4695fdd63037ead")

    def test_incomplete_disk_requires_matching_expansion_before_resume(self):
        self.fake_assets()
        def lima(ctx, command, *args, **kwargs):
            if command == "template":
                self.assertEqual(args[:2], ("copy", "--embed-all"))
                self.assertEqual(ctx["env"]["LIMA_HOME"], str(ctx["lima_home"]))
                self.assertEqual(Path(args[-2]), ctx["source"])
                for directory in (ctx["profile_dir"], ctx["instance"], ctx["state_dir"]):
                    self.assertNotIn(directory, Path(args[-1]).resolve().parents)
                Path(args[-1]).write_bytes(b"expanded")
            return b""
        self.use(patch.object(guest, "_lima", side_effect=lima))
        ctx = guest.prepare(request(_first_hop_sha256=BINDING), 7897)
        ctx["instance"].mkdir(mode=0o700)
        disk = ctx["instance"] / "disk"
        disk.write_bytes(b"old disk")
        marker = ctx["marker"].read_bytes()
        live = ctx["instance"] / "lima.yaml"
        live.write_bytes(b"unexpected")
        with self.assertRaisesRegex(GuestError, "差异"):
            guest.preview(request(), 7897)
        live.write_bytes(b"expanded")
        self.assertEqual(guest.preview(request(), 7897)["instance"], "existing")
        for key, message in (("source", "源 YAML"), ("wrapper", "启动入口")):
            path = ctx[key]
            backup = path.with_suffix(".saved")
            path.rename(backup)
            with self.subTest(key=key), self.assertRaisesRegex(GuestError, message):
                guest.preview(request(), 7897)
            backup.rename(path)
        live.unlink()
        with self.assertRaisesRegex(GuestError, "lima.yaml.*恢复"):
            guest.preview(request(), 7897)
        with self.assertRaisesRegex(GuestError, "lima.yaml.*恢复"):
            guest.create(ctx)
        self.assertEqual(ctx["marker"].read_bytes(), marker)
        self.assertEqual(disk.read_bytes(), b"old disk")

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

    def test_app_milestones_distinguish_dependency_and_cli_reuse_without_raw_output(self):
        ctx = dict(env={}, assets={}, guest_uid=1000, instance=self.home, name="demo")
        for packages, cli, expected in (
                (b"packages mozilla sources dependencies configured service",
                 b"manifest signature signed existing downloaded install installed",
                 ("索引已更新", "下载完成", "已首次安装")),
                (b"packages present service", b"manifest signature signed existing reused",
                 ("跳过软件源更新", "复用原程序"))):
            streams = iter((packages, cli))
            updates = []

            def install(args, script, env, notify):
                for event in next(streams).split():
                    notify(event)
                    notify(FIXTURE_VALUE.encode())
                return 0

            with patch.object(guest, "verify_egress"), patch.object(guest, "_browser_script", return_value=""), \
                    patch.object(guest, "_put"), patch.object(guest.assets, "run_install", side_effect=install):
                guest.apps(ctx, updates.append)
            for detail in (*expected, "GPG 签名通过", "Firefox", "noVNC", "Git"):
                self.assertIn(detail, updates[-1])
            self.assertNotIn(FIXTURE_VALUE, str(updates))
            self.assertNotIn("正在", updates[-1])

    def test_verify_reports_only_plain_cli_version_after_checks(self):
        ctx = {"name": "demo", "state_dir": self.home}
        with patch.object(guest, "_deploy", return_value=0), patch.object(guest, "verify_egress"), \
                patch.object(guest, "_ssh") as ssh, patch.object(guest, "_browser_session"), \
                patch.object(guest, "_ctl"), patch.object(guest, "diagnostics", return_value="ready"):
            for output in (b"2.1.331", b"2.1.333", b"", b"2.1.332-dev", b"2.1.332\n" + FIXTURE_VALUE.encode()):
                ssh.return_value.stdout = output
                with self.assertRaisesRegex(GuestError, "2.1.332"):
                    guest.verify(ctx)
            for output in (b"2.1.332 (Claude Code)\n", b"2.1.332"):
                updates = []
                ssh.return_value.stdout = output
                result = guest.verify(ctx, updates.append)
                self.assertEqual(result.get("deployed_version"), "2.1.332")
                self.assertEqual(result["login"], "unverified")
                self.assertNotIn(FIXTURE_VALUE, str((updates, result)))
                for detail in ("命令试运行通过", "会话检查通过", "出口 · 检查通过"):
                    self.assertIn(detail, updates[-1])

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
            guest._install_app(ctx,"claude",report)
        self.assertNotIn(FIXTURE_VALUE,str(updates))
        self.assertEqual(sum("128,348,160" in text for text in updates),1)
        self.assertIn("SHA-256",updates[-2])
        self.assertIn("安装",updates[-1])
        for code, reason in ((80,"下载"),(81,"SHA-256"),(82,"停滞"),(1,"安装"),(255,"SSH"),
                             (84,"2.1.332"),(85,"签名"),(86,"权限"),(87,"离线包"),(88,"ARM64")):
            with patch.object(guest.assets,"run_install",return_value=code), self.assertRaisesRegex(GuestError,reason):
                guest._install_app(ctx,"claude",report)
        with self.assertRaisesRegex(GuestError,"超时"):
            guest.assets.run_install(["/bin/sleep","5"],b"",ctx["env"],report,timeout=0.1)


class ClaudeInstallerTests(unittest.TestCase):
    cli = b"\x7fELF\x02\x01" + bytes(12) + b"\xb7\x00"

    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.root = Path(work.name).resolve()
        self.target = self.root / "usr/local/bin/claude"
        self.target.parent.mkdir(parents=True)
        self.cache = self.root / "claude"
        self.requests = self.root / "requests"
        self.requests.touch()
        # No host curl, GPG or credentials are reachable through this PATH.
        tools = self.root / "tools"
        tools.mkdir()
        self.env = {"PATH": str(tools), "HOME": str(self.root)}
        (tools / "python3").symlink_to(sys.executable)
        def tool(name, body):
            file = tools / name
            file.write_text(f"#!{sys.executable}\n" + body)
            file.chmod(0o700)
        tool("curl", r"""import os, sys
from pathlib import Path
url = sys.argv[-1]
assert url.startswith("https://downloads.claude.ai/")
assert "--insecure" not in sys.argv and "-k" not in sys.argv
assert "--max-time" in sys.argv and "--max-filesize" in sys.argv
assert sys.argv[sys.argv.index("--proto") + 1] == "=https"
assert sys.argv[sys.argv.index("--proto-redir") + 1] == "=https"
output = Path(sys.argv[sys.argv.index("-o") + 1])
path = url.split(".ai/")[1]
with open("requests", "a") as log:
    print(path, file=log)
if not path.endswith("/claude"):
    output.write_bytes(Path(path).read_bytes())
    sys.exit(0)
assert "--speed-limit" in sys.argv and "--speed-time" in sys.argv
package = Path(path).read_bytes()
if os.environ.get("CORRUPT"):
    output.write_bytes(b"bad bytes")
elif os.environ.get("INTERRUPT"):
    output.write_bytes(package[:9])
    sys.exit(28)
elif "--continue-at" in sys.argv:
    assert output.read_bytes() == package[:9]
    if os.environ.get("REFUSE_RANGE"):
        sys.exit(33)
    with output.open("ab") as handle:
        handle.write(package[9:])
else:
    output.write_bytes(package)
""")
        tool("gpg", """import os, sys
from pathlib import Path
assert "--no-options" in sys.argv and "--batch" in sys.argv
home = Path(sys.argv[sys.argv.index("--homedir") + 1])
assert home.parent == Path.cwd() and not home.stat().st_mode & 0o077
if "--dearmor" in sys.argv:
    assert Path(sys.argv[-1]).read_bytes() == b"test key"
    Path(sys.argv[sys.argv.index("--output") + 1]).write_bytes(b"ring")
    sys.exit(0)
assert "--no-default-keyring" in sys.argv and "--no-auto-key-retrieve" in sys.argv
assert Path(sys.argv[sys.argv.index("--keyring") + 1]).read_bytes() == b"ring"
assert "--verify" in sys.argv and Path(sys.argv[-1]).name == "manifest.json"
assert Path(sys.argv[-2]).read_bytes() == b"test signature"
primary = os.environ.get("PRIMARY", "31DDDE24DDFAB679F42D7BD2BAA929FF1A7ECACE")
print("[GNUPG:] VALIDSIG", "A"*40, "2026-01-02 1767312000 0 4 0 22 8 00", primary)
if os.environ.get("EXPIRED"):
    print("[GNUPG:] EXPKEYSIG expired")
sys.exit(2 if os.environ.get("BAD_SIG") else 0)
""")
        self.releases = self.root / "claude-code-releases"
        (self.root / "keys").mkdir()
        (self.root / "keys/claude-code.asc").write_bytes(b"test key")
        self.release(self.cli)

    def release(self, binary, *, manifest_version=None):
        version = guest.assets.CLAUDE_VERSION
        self.pin = guest.assets.digest(binary)
        directory = self.releases / version
        (directory / "linux-arm64").mkdir(parents=True, exist_ok=True)
        (directory / "linux-arm64/claude").write_bytes(binary)
        manifest = {"version": manifest_version or version,
                    "platforms": {"linux-arm64": {"checksum": guest.assets.digest(binary)}}}
        (directory / "manifest.json").write_text(json.dumps(manifest))
        (directory / "manifest.json.sig").write_bytes(b"test signature")

    def install(self, code=0, *, offline=None, **env):
        assets = {} if offline is None else {"claude": (self.cache, guest.assets.digest(offline))}
        with patch.object(guest, "INCOMING", str(self.root)), patch.object(guest.assets, "CLAUDE_SHA256", self.pin):
            script = guest._apps_script({"guest_uid": 1000, "assets": assets})
        script = script.replace("/usr/local/bin/claude", str(self.target))
        self.requests.write_text("")
        result = subprocess.run(["/bin/sh", "-s", "--", "claude"], input=script, text=True, timeout=30,
                                capture_output=True, env={**self.env, **env})
        self.assertEqual(result.returncode, code, result.stderr)
        self.events = result.stdout.splitlines()
        self.assertFalse(list(self.target.parent.glob(".claude-*")))
        calls = self.requests.read_text().splitlines()
        self.assertNotIn("claude-code-releases/latest", calls)
        if calls:
            self.assertIn("claude-code-releases/2.1.332/manifest.json", calls)
        if offline is not None:
            self.assertFalse(calls)
        return sum(path.endswith("/claude") for path in calls)

    def test_install_reuse_and_replace_even_after_manual_update(self):
        self.assertEqual(self.install(), 1)
        self.assertEqual(self.events[:4], ["manifest", "signature", "signed", "existing"])
        self.assertEqual(self.events[-4:], ["verify", "downloaded", "install", "installed"])
        self.assertEqual(self.target.read_bytes(), self.cli)
        before = self.target.stat()
        self.assertEqual(before.st_mode & 0o777, 0o755)
        self.assertEqual(self.install(), 0)
        self.assertEqual(self.events[-1], "reused")
        self.assertEqual(self.target.stat().st_ino, before.st_ino)
        for version in ("1.2.4", "1.2.5"):
            binary = self.cli + version.encode()
            self.release(binary)
            self.assertEqual(self.install(), 1)
            self.assertEqual(self.events[-1], "replaced")
            self.assertEqual(self.target.read_bytes(), binary)
        self.target.write_bytes(b"#!/bin/sh\n: > executed\n")
        self.assertEqual(self.install(), 1)
        self.assertFalse((self.root / "executed").exists())
        self.assertEqual(self.target.read_bytes(), binary)

    def test_bad_release_or_download_keeps_installed_file(self):
        self.install()
        before = self.target.stat()
        self.release(self.cli + b"new")
        for code, env in [(85, dict(BAD_SIG="1")), (85, dict(PRIMARY="B"*40)), (85, dict(EXPIRED="1")),
                          (81, dict(CORRUPT="1"))]:
            with self.subTest(env=env):
                self.assertEqual(self.install(code, **env), 3 if code == 81 else 0)
                if code == 85:
                    self.assertEqual(self.events, ["manifest", "signature"])
        self.release(b"not an ARM64 binary")
        self.install(88)
        self.release(self.cli, manifest_version="2.1.333")
        self.assertEqual(self.install(84), 0)
        self.release(self.cli + b"wrong signed package")
        self.pin = guest.assets.digest(self.cli)
        self.assertEqual(self.install(84), 0)
        self.assertEqual(self.target.stat().st_ino, before.st_ino)
        self.assertEqual(self.target.read_bytes(), self.cli)

    def test_interrupted_upgrade_resumes_and_restarts_on_range_refusal(self):
        self.install()
        for version, refuse in (("1.2.4", False), ("1.2.5", True)):
            old = self.target.read_bytes()
            binary = self.cli + version.encode()
            self.release(binary)
            self.cache.write_bytes(b"truncated previous cache")
            partial = self.root / (".claude." + guest.assets.digest(binary) + ".part")
            partial.symlink_to(self.target)
            self.install(83)
            partial.unlink()
            self.assertEqual(self.install(82, INTERRUPT="1"), 3)
            self.assertEqual(self.target.read_bytes(), old)
            self.assertEqual(self.cache.read_bytes(), b"truncated previous cache")
            self.assertEqual(partial.read_bytes(), binary[:9])
            self.assertEqual(self.install(REFUSE_RANGE="1" if refuse else ""), 2 if refuse else 1)
            self.assertTrue(any(event.startswith("resume ") for event in self.events))
            self.assertEqual(self.target.read_bytes(), binary)
            self.assertFalse(partial.exists())

    def test_unsafe_destinations_blocked_before_download(self):
        self.target.symlink_to(self.root / "missing")
        self.install(86)
        self.assertTrue(self.target.is_symlink())
        self.target.unlink()
        self.target.write_bytes(self.cli)
        self.target.chmod(0o777)
        self.install(86)
        self.target.chmod(0o755)
        os.link(self.target, self.root / "other")
        self.install(86)
        self.target.unlink()
        self.target.mkdir()
        self.install(86)
        self.target.rmdir()
        self.target.parent.chmod(0o777)
        self.install(86)
        self.target.parent.rmdir()
        self.target.parent.symlink_to(self.root)
        self.install(86)
        self.assertFalse(self.requests.read_text())

    def test_offline_only_accepts_specified_digest_and_never_overwrites_conflict(self):
        self.cache.write_bytes(b"bad")
        self.install(81, offline=self.cli)
        self.cache.write_bytes(self.cli)
        self.install(offline=self.cli)
        self.assertEqual(self.events, ["existing", "offline", "install", "installed"])
        before = self.target.stat()
        self.install(offline=self.cli)
        other = self.cli + b"new"
        self.cache.write_bytes(other)
        self.pin = guest.assets.digest(other)
        self.install(87, offline=other)
        self.assertEqual(self.target.stat().st_ino, before.st_ino)
        self.assertEqual(self.target.read_bytes(), self.cli)


if __name__ == "__main__":
    unittest.main()
