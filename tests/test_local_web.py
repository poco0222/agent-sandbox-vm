"""Local console over loopback with synthetic profiles, fake applications and no public network."""
import json
import os
import stat
import subprocess
import threading
from unittest.mock import patch

from test_host_environments import HostCase
from test_vm_web import request_body
from host_fixture import snapshot
from vmsetup import engine, hosts, local, web


class LocalTests(HostCase):
    def setUp(self):
        super().setUp()
        self.directory = self.mac.state / "web"

    def test_terminal_uses_managed_launcher_and_private_workspace(self):
        host = self.deploy("work")
        body = dict(kind="host", name="work", confirmed=True)
        with patch.object(web, "open_terminal") as launch:
            self.assertTrue(self.post("terminal", body)["opened"])
            workspace = self.mac.home / "DevTools/workspaces/claude-work"
            launch.assert_called_once_with(["/usr/bin/env", "-C", str(workspace), str(host.launcher)])
            self.assertEqual(stat.S_IMODE(workspace.stat().st_mode), 0o700)
            self.post("terminal", body, expected=409)
            self.server.next_terminal = 0
            workspace.rmdir()
            workspace.symlink_to(self.mac.home)
            self.post("terminal", body, expected=409)
            workspace.unlink()
            self.server.next_terminal = 0
            host.launcher.write_text("changed")
            self.post("terminal", body, expected=409)
            self.assertEqual(launch.call_count, 1)

    def test_damaged_records_are_isolated_and_never_republished(self):
        self.deploy("blue")
        self.deploy("green")
        broken = self.directory / "blue/status.json"
        broken.write_text('{"name":"blue"}')
        rows = {row["name"]: row for row in self.post("local/list")["hosts"]}
        self.assertTrue(rows["blue"]["last"]["record_error"])
        self.assertEqual(rows["green"]["last"]["state"], "complete")
        self.assertTrue(rows["green"]["ready"])
        self.post("local/preview", {"name":"blue", "resume":True}, expected=422)
        self.assertEqual(broken.read_text(), '{"name":"blue"}')
        ledger = self.directory / "status.json"
        for raw in ('{', '{}', '{"name":"green"}', '[]', '{"name":[]}', '{"name":"green","state":"complete","step":"app","code":"private-value"}'):
            ledger.write_text(raw)
            with self.subTest(raw=raw):
                status = self.post("local/status")
                self.assertTrue(status["record_error"])
                self.assertEqual(status["state"], "action_required")
                self.assertNotIn("private-value", str(status))
        with engine._instance_lock(self.directory, create=True):
            self.assertEqual(self.post("local/status")["state"], "running")
        broken.chmod(0o644)
        self.assertTrue(local.status("blue")["record_error"])

    def prepare_publish(self):
        request = self.request_for("work")
        plan = self.post("local/preview", request)
        self.assertEqual(self.run_stage(plan)["state"], "action_required")
        self.add_listener(plan["port"])
        self.effective()
        return {**request, "resume": True}

    def test_host_auto_route_publication_and_drift(self):
        from vmsetup import network
        self.mac.write(self.mac.subscription, json.dumps({'proxies':self.network['proxies'], 'rules':['MATCH,DIRECT']}))
        source = network.catalog()[0]
        node = self.network['proxies'][0]
        body = dict(env='work', landing=dict(server='192.0.2.10', port=443, type='socks5'),
                    resume=False, subscription=source['id'], node=node['name'], mounts=[])
        self.mock(patch.object(web.egress, 'measure', side_effect=lambda req: dict(
            req, source_digest=network.node_digest(node), egress_ip='203.0.113.8', timezone='Europe/Paris')))
        self.mock(patch.object(network.clash, 'offline_validate'))
        verify = self.mock(patch.object(network, 'verify_connection'))
        plan = self.post('local/prepare', body)
        self.assertTrue(plan['maintenance'])
        paused = self.run_stage(plan)
        self.assertEqual(paused['state'], 'action_required', paused)
        self.assertEqual([(s["id"], s["state"]) for s in paused["steps"]], [
            ("check", "complete"), ("dependencies", "complete"), ("listener", "complete"),
            ("reload", "action_required")])
        body['resume'] = True
        self.assertEqual(self.post('local/prepare', body)['action'], 'reload')
        overlay = next(self.mac.subscription.parent.glob('m-asvm-*.yaml'))
        self.network.update(network.helper('parse', overlay.read_bytes()))
        self.effective()
        ready = self.post('local/prepare', body)
        self.assertEqual(ready['action'], 'publish')
        self.assertEqual(self.run_stage(ready)['state'], 'complete')
        verify.assert_called()
        self.network['proxies'][0]['server'] = '192.0.2.20'
        self.effective()
        self.assertFalse(self.post('local/list')['hosts'][0]['checks']['listener'])

    def test_two_vps_without_subscription_nodes_survive_reload(self):
        from vmsetup import network
        self.network.update({'proxies': [], 'proxy-groups': []})
        self.mac.write(self.mac.subscription, json.dumps(self.network))
        self.effective()
        with self.assertRaisesRegex(web.SetupError, '未找到'):
            network.catalog()
        first = dict(type='socks5', server='8.8.4.4', port=1080, username='demo', password='entry-fixture')
        body = dict(env='work', first_hop=first, mounts=[],
                    landing=dict(type='socks5', server='1.1.1.1', port=443, username='demo', password='exit-fixture'))
        self.mock(patch.object(web.egress, 'fetch', return_value=dict(ip='8.8.8.8', timezone='Europe/Paris')))
        self.mock(patch.object(network.clash, 'offline_validate'))
        verify = self.mock(patch.object(network, 'verify_connection'))
        seen = self.post('local/measure', body)
        self.assertNotIn('fixture', json.dumps(seen))
        body.update(resume=False, seen_exit={k:seen[k] for k in ('egress_ip','timezone')})
        plan = self.post('local/prepare', body)
        self.assertNotIn('fixture', json.dumps(plan))
        self.assertEqual(self.run_stage(plan)['state'], 'action_required')
        body['resume'] = True
        self.assertEqual(self.post('local/prepare', body)['action'], 'reload')
        overlay = next(self.mac.subscription.parent.glob('m-asvm-*.yaml'))
        self.network.update(network.helper('parse', overlay.read_bytes()))
        self.effective()
        ready = self.post('local/prepare', body)
        self.assertEqual(ready['action'], 'publish')
        self.assertEqual(self.run_stage(ready)['state'], 'complete')
        self.assertEqual(verify.call_args.args[5]['server'], first['server'])
        self.assertEqual(verify.call_args.kwargs['route']['proxies']['dialer-proxy'], verify.call_args.args[5]['name'])
        self.assertNotIn('fixture', json.dumps(self.post('local/status')))

    def test_first_retry_reuse_and_private_progress(self):
        self.assertEqual(self.post("local/status"), {"state": "idle"})
        request = self.prepare_publish()
        host = hosts.envs.managed(self.mac.home, "work")
        before = snapshot(self.mac.home)
        plan = self.post("local/preview", request)
        self.assertEqual(plan["action"], "publish")
        self.assertEqual(before, snapshot(self.mac.home))
        with patch.object(local.runtime, "check_proxy", side_effect=ValueError("private-value")):
            result = self.run_stage(plan)
        self.assertEqual(result["state"], "failed")
        self.assertEqual([s["state"] for s in result["steps"]],
                         ["complete"] * 3 + ["failed"] + ["pending"] * 3)
        self.assertFalse(host.config.exists())
        self.assertFalse(host.entry.exists())
        self.assertEqual(self.run_stage(self.post("local/preview", request))["state"], "complete")
        self.assertEqual(stat.S_IMODE(host.config.stat().st_mode), 0o600)
        config_time = host.config.stat().st_mtime_ns
        again = self.run_stage(self.post("local/preview", {"name":"work", "resume":True}))
        self.assertEqual(again["state"], "complete")
        self.assertEqual([s["state"] for s in again["steps"]], ["complete"] * 7)
        self.assertEqual(host.config.stat().st_mtime_ns, config_time)
        ledger = self.directory / "status.json"
        self.assertEqual(stat.S_IMODE(ledger.stat().st_mode), 0o600)
        self.assertEqual(stat.S_IMODE(self.directory.stat().st_mode), 0o700)
        for value in [str(self.mac.root), str(plan["port"]), request["egress_ip"], plan["ticket"], "private-value"]:
            self.assertNotIn(value, ledger.read_text() + json.dumps(result) + json.dumps(again))
        engine._write_progress(self.directory, {"name":"work", "state":"running", "step":"exit", "code":"exit"})
        with engine._instance_lock(self.directory, create=True):
            self.assertEqual(self.post("local/status")["state"], "running")
        self.assertEqual(self.post("local/status")["state"], "action_required")
        self.assertNotIn("steps", self.post("local/status"))
        engine._write_progress(self.directory, {"name":"work", "state":"running", "step":"check",
                                                "code":"check", "action":"publish", "review":True})
        interrupted = self.post("local/status")
        self.assertEqual(interrupted["steps"][4]["id"], "review")
        self.assertEqual(interrupted["steps"][4]["state"], "action_required")

    def test_legacy_web_disabled_and_progress_ignored(self):
        self.mac.write(self.mac.config, "broken")
        self.mac.state.mkdir(parents=True, mode=0o700)
        self.directory.mkdir(mode=0o700)
        for state in ("running", "complete", "action_required"):
            engine._write_progress(self.directory, {"state": state, "step":"app", "code":"done"})
            self.assertEqual(self.post("local/status"), {"state": "idle"})
        before = snapshot(self.mac.home)
        self.post("local/detect", expected=404)
        self.assertEqual(self.post("local/list")["hosts"], [])
        self.post("local/verify", {"name":"kit"}, expected=404)
        for body in ({}, {"port":"17898","egress_ip":"203.0.113.8"}, {"choice":"legacy"},
                     {"config_file":str(self.mac.config)}, {"subscription_file":str(self.mac.subscription)},
                     {"group":"sample"}, {"dependencies":True, "port":"17898"}):
            self.post("local/preview", body, expected=400)
        self.assertFalse(self.server.tickets)
        self.assertEqual(before, snapshot(self.mac.home))

    def test_tickets_permissions_and_drift(self):
        self.post("local/status", headers={"X-Panel-Nonce": "bad"}, expected=403)
        self.post("local/preview", headers={"X-Panel-Write-Token": "bad"}, expected=403)
        for data in ({"env": "local"}, {"choice": "bogus"}, {"port": 1234}, {"group": "\n"},
                     {"config_file": "../x"}, {"subscription_file": "/foo/../bar"}):
            self.post("local/preview", data, expected=400)
        request = self.prepare_publish()
        with patch.object(web, "PREVIEW_TTL", -1):
            expired = self.post("local/preview", request)
        self.post("local/run", {"ticket": expired["ticket"], "maintenance": False}, expected=409)
        vm = self.post("preview", {**request_body(), "env": "local"})
        plan = self.post("local/preview", request)
        self.post("run", {"ticket": plan["ticket"], "maintenance": True}, expected=409)
        self.post("local/run", {"ticket": vm["ticket"], "maintenance": False}, expected=409)
        self.network['rules'] = self.network['rules'][:13]
        self.effective()
        self.assertEqual(self.run_stage(plan)["state"], "failed")
        self.assertFalse(hosts.envs.managed(self.mac.home, "work").entry.exists())
        self.assertEqual(self.post("status", {"env": "local"})["state"], "idle")

    def test_vm_and_host_mutex_and_replay(self):
        request = self.prepare_publish()
        vm = self.post("preview", {**request_body(), "env": "local"})
        start_vm = {"ticket": vm["ticket"], "maintenance": True}
        plan = self.post("local/preview", request)
        start = {"ticket": plan["ticket"], "maintenance": False}
        began, release = threading.Event(), threading.Event()
        def block(*_):
            began.set()
            self.assertTrue(release.wait(5))
        with patch.object(local.runtime, "check_proxy", side_effect=block) as verify:
            self.post("local/run", start, expected=202)
            self.assertTrue(began.wait(3))
            self.post("local/run", start, expected=202)
            self.post("run", start_vm, expected=409)
            self.assertEqual(self.post("instances")["instances"], [])
            progress = self.post("local/status")
            self.assertEqual(progress["state"], "running")
            self.assertEqual([(s["id"], s["state"]) for s in progress["steps"] if s["state"] == "running"],
                             [("exit", "running")])
            release.set()
            self.server.thread.join(5)
            self.assertEqual(verify.call_count, 1)
        retry = self.post("local/preview", {"name":"work", "resume":True})
        self.post("run", start_vm, expected=202)
        self.assertTrue(self.engine.entered.wait(3))
        self.post("local/run", {**start, "ticket": retry["ticket"]}, expected=409)
        self.assertEqual(self.post("local/status")["state"], "complete")
        self.engine.release.set()

    def test_managed_installer_consent_and_cleanup(self):
        host = self.mac
        request = {"dependencies":True}
        chrome = host.chrome / "Contents/MacOS/Google Chrome"
        chrome.unlink()
        plan = self.post("local/preview", request)
        self.assertEqual(plan["package"], local.deps.CHROME)
        self.post("local/run", {"ticket": plan["ticket"], "maintenance": False}, expected=409)
        original = subprocess.run
        opened = []
        def intercept(command, **kwargs):
            if command[0] in ("/usr/bin/xattr", "/usr/bin/open"):
                opened.append(command)
                return subprocess.CompletedProcess(command, 0)
            return original(command, **kwargs)
        with patch.object(local.deps, "fetch", side_effect=lambda _, path: path.write_bytes(b"fixture")) as fetch, \
                patch.object(subprocess, "run", side_effect=intercept):
            self.post("local/run", {"ticket":plan["ticket"], "maintenance":False, "package":plan["package"]}, expected=202)
            self.server.thread.join(8)
            result = self.post("local/status")
            self.assertEqual(result["state"], "action_required")
            self.assertEqual([s["id"] for s in result["steps"]], ["check", "dependencies"])
            self.assertEqual(self.post("local/status"), result)
            self.post("local/preview", request)
            self.assertEqual(fetch.call_count, 1)
        self.assertEqual([args[0] for args in opened], ["/usr/bin/xattr", "/usr/bin/open"])
        self.assertIn("com.apple.quarantine", opened[0])
        artifact = self.directory / "installers/Google Chrome.dmg"
        self.assertEqual(artifact.read_bytes(), b"fixture")
        self.assertEqual(stat.S_IMODE(artifact.stat().st_mode), 0o600)
        host.write(chrome, "installed", 0o700)
        self.deploy("work")
        self.assertFalse(artifact.exists())

    def test_missing_listener_separate_maintenance_and_reload(self):
        request = self.request_for("sample")
        network = local.clash.NetworkPlan(self.mac.home, 17898, "示例出口", (),
                                          (("profiles.yaml", b"fixture"),), "sensitive text")
        with patch.object(local.clash, "preview_network", return_value=network), \
                patch.object(local.clash, "apply_network") as apply:
            plan = self.post("local/preview", request)
            self.assertTrue(plan["relaunch"])
            self.assertNotIn("示例出口", json.dumps(plan, ensure_ascii=False))
            self.post("local/run", {"ticket": plan["ticket"], "maintenance": False}, expected=409)
            apply.assert_not_called()
            apply.side_effect = local.runtime.SetupError("更新扩展引用前，需退出")
            waiting = self.run_stage(plan)
            self.assertIn("完全退出", waiting["message"])
            self.assertEqual([s["state"] for s in waiting["steps"]], ["complete", "complete", "action_required", "pending"])
            request["resume"] = True
            apply.side_effect = None
            result = self.run_stage(self.post("local/preview", request))
            self.assertIn("重新打开", result["message"])
            self.assertFalse(hosts.envs.managed(self.mac.home, "sample").config.exists())
            self.assertNotIn("示例出口", (self.directory / "status.json").read_text())
        with patch.object(local.clash, "preview_network", return_value=local.clash.NetworkPlan(
                self.mac.home, 17898, "示例出口", (), (), "")):
            plan = self.post("local/preview", request)
            self.assertEqual(plan["action"], "reload")
            self.assertNotIn("ticket", plan)

    def test_reserved_host_ports_and_registration_retry(self):
        request = self.prepare_publish()
        plan = self.post("local/preview", request)
        marker = self.mac.repo / "envs/local/.asvm-owner.json"
        self.mac.write(marker, json.dumps({"ports": {"SSH_LOCAL_PORT": plan["port"]}}))
        self.post("local/preview", request, expected=422)
        marker.unlink()
        with patch.dict(os.environ, REGISTER_FAIL="1"):
            self.assertEqual(self.run_stage(self.post("local/preview", request))["state"], "failed")
        self.assertTrue(hosts.envs.managed(self.mac.home, "work").entry.is_file())
        again = self.post("local/preview", {"name":"work", "resume":True})
        self.assertEqual(self.run_stage(again)["state"], "complete")

    def test_stopped_vm_legacy_ports_and_guest_only_tunnel(self):
        host = self.mac
        directory = host.home / "DevTools/state/legacy-vm"
        directory.mkdir(mode=0o700, parents=True)
        host.write(directory / "ctl.sh", "fixture", 0o700)
        host.write(directory / "env.sh", 'ENV_NAME=legacy\nSTATE_DIR="$HOME/DevTools/state/legacy-vm"\n'
                   'LIMA_BIN=/fake/bin/limactl\nLIMA_HOME=/fake/lima\nLIMA_INSTANCE=legacy\n'
                   'SSH_LOCAL_PORT=20001\nORCA_PORT=20002\nBROWSER_VNC_PORT=20003\n'
                   'VM_TUNNEL_PORT=17898\nHOST_PROXY_PORT=20004\n')
        reserved = hosts.reserved()
        self.assertTrue(set(range(20001, 20005)) <= reserved)
        self.assertNotIn(17898, reserved)

    def test_recheck_inside_install_lock(self):
        request = self.prepare_publish()
        host = hosts.envs.managed(self.mac.home, "work")
        def replace(*_):
            self.mac.write(host.entry, "foreign")
        with patch.object(local.runtime, "check_proxy", side_effect=replace):
            result = self.run_stage(self.post("local/preview", request))
        self.assertEqual(result["state"], "failed")
        self.assertFalse(host.config.exists())
        self.assertEqual(host.entry.read_text(), "foreign")
