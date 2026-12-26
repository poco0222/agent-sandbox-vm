import copy
from concurrent.futures import ThreadPoolExecutor
import fcntl
import http.client
import io
import json
import os
from pathlib import Path
import re
import secrets
import shlex
import subprocess
import sys
import tempfile
import threading
import unittest
from contextlib import redirect_stderr
from types import SimpleNamespace
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from vmsetup import SetupError, engine, web


CATALOG_VALUE = secrets.token_hex(12)
LANDING_VALUE = secrets.token_hex(12)


def ready_report(ready):
    checks = dict.fromkeys(web.panel.READY_HOST_CHECKS + web.panel.READY_GUEST_CHECKS, "pass" if ready else "skipped")
    if not ready:
        checks.update(vm="pass", vm_agent="pass", host_proxy="pass", tunnel_agent="pass", clash_rules="fail")
    return {"schema_version": 1, "checked_at": web.panel.now(), "ready": ready,
            "blockers": [] if ready else ["clash_rules_fail"], "checks": checks,
            "egress": {"checked": ready, "expected_matched": True if ready else None,
                       "status": "pass" if ready else "skipped", "reason": "matched" if ready else "preflight_blocked"},
            "unverified": ["claude_auth", "claude_quota_or_rate_limit", "firewall_fault_drill"]}


class FakeEngine:
    available = True
    maintenance = True
    fingerprint = "a" * 64
    fail_once = False

    def __init__(self):
        self.calls = []
        self.records = {}
        self.entered = threading.Event()
        self.release = threading.Event()

    def catalog(self, source):
        self.calls.append(("catalog", source))
        if not self.available:
            raise SetupError("未找到可用节点，请准备本地缓存后重新检测。")
        return [{"id": "saved", "label": "合成订阅", "nodes": ["首跳测试"], "token": CATALOG_VALUE}]

    def preview(self, request):
        candidates = self.catalog(request.get("subscription_file"))
        if not any(s["id"] == request["subscription"] and request["node"] in s["nodes"] for s in candidates):
            raise SetupError("所选首跳已不可用。")
        self.calls.append(("preview", copy.deepcopy(request)))
        return {"requires_maintenance": self.maintenance, "fingerprint": self.fingerprint,
                "mounts": request["mounts"], "host_port": 18080, "host_requires_maintenance": self.maintenance,
                "guest": {"ports": dict(SSH_LOCAL_PORT=20022, BROWSER_VNC_PORT=20080),
                          "requires_maintenance": False},
                "summary": "宿主首跳监听端口 18080，维护共享 Clash 配置。"}

    def status(self, env):
        return self.records.get(env, {"env": env, "state": "idle", "steps": []})

    def run(self, request, *, expected_plan=None):
        self.calls.append(("run", copy.deepcopy(request)))
        env = request["env"]
        before_write = {"env": env, "state": "action_required", "steps": [
            {"id": "preview", "label": "核对部署预览", "state": "action_required", "message": "请重新预览。"}
        ]}
        try:
            if expected_plan != self.preview(request):
                return before_write
        except SetupError:
            return before_write
        self.records[env] = {"env": env, "state": "running", "steps": []}
        self.entered.set()
        if not self.release.wait(4):
            raise RuntimeError("release timed out")
        if self.fail_once:
            self.fail_once = False
            state, message = "failed", "首跳未通过，请修正后继续。\npassword: output-secret\nhttps://test.invalid/private-link"
        else:
            state, message = "complete", "客机基础验收通过。"
        self.records[env] = {"env": env, "state": state, "steps": [
            {"id": "first_hop", "label": "实测宿主首跳", "state": state, "message": message}
        ], "private": "record-secret"}
        return self.records[env]


def request_body():
    return {"env": "review-test", "subscription": "saved", "node": "首跳测试", "egress_ip": "198.51.100.2",
            "timezone": "America/Los_Angeles", "mounts": ["/tmp/synthetic-project"], "agentspeed": False,
            "subscription_file": "/tmp/test-subscription.yaml",
            "landing": {"type": "socks5", "server": "192.0.2.33", "port": 1080, "password": LANDING_VALUE}}


class ConsoleTestCase(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.home = Path(temporary.name).resolve()
        isolated = patch.dict(os.environ, HOME=str(self.home))
        isolated.start()
        self.addCleanup(isolated.stop)
        self.root = self.home / "DevTools/state"
        self.engine = FakeEngine()
        self.server = web.Server(self.engine)
        self.listener = threading.Thread(target=self.server.serve_forever, kwargs={"poll_interval": 0.01})
        self.listener.start()
        self.addCleanup(self.stop_server)
        self.control = parse_qs(urlsplit(self.server.launch_url).fragment)["write"][0]
        self.nonce = self.get_nonce()

    def stop_server(self):
        self.engine.release.set()
        if self.server.thread is not None:
            self.server.thread.join(5)
        self.server.shutdown()
        self.listener.join(5)
        self.server.server_close()

    def call(self, method, path, data=None, headers=None):
        connection = http.client.HTTPConnection("127.0.0.1", self.server.server_port, timeout=4)
        try:
            connection.request(method, path, data, headers or {})
            result = connection.getresponse()
            return result.status, result.read(), result.headers
        finally:
            connection.close()

    def get_nonce(self):
        code, body, headers = self.call("GET", "/")
        self.assertEqual(code, 200)
        self.assertEqual(headers["Cache-Control"], "no-store")
        self.assertIn("frame-ancestors 'none'", headers["Content-Security-Policy"])
        self.assertNotIn(b"__PANEL_NONCE__", body)
        self.assertNotIn(b"__PANEL_MODE__", body)
        self.assertIn(b'name="panel-mode" content="console"', body)
        self.assertFalse(self.control.encode() in body, "ordinary GET exposed the independent control credential")
        nonce = re.search(rb'name="control-token" content="([\w-]+)"', body)[1].decode()
        self.assertIn(f'<script nonce="{nonce}">'.encode(), body)
        self.assertIn(f"script-src 'nonce-{nonce}'", headers["Content-Security-Policy"])
        self.assertIn(f"style-src 'nonce-{nonce}'", headers["Content-Security-Policy"])
        return nonce

    def post(self, api, body=None, *, headers=None, raw=None, expected=200):
        data = raw if raw is not None else json.dumps({} if body is None else body).encode()
        default_headers = {"Origin": self.server.origin, "Content-Type": "application/json",
                           "X-Panel-Nonce": self.nonce, "X-Panel-Write-Token": self.control}
        code, payload, _ = self.call("POST", "/api/" + api, data, {**default_headers, **(headers or {})})
        self.assertEqual(code, expected, payload)
        return json.loads(payload)


class WebTests(ConsoleTestCase):
    def test_simulation_has_its_own_sandbox_without_console_permissions(self):
        for headers in ({"Host":"wrong.test"}, {"Sec-Fetch-Site":"cross-site"}, {"Origin":"null"}):
            self.assertEqual(self.call("GET", "/simulation", headers=headers)[0], 403)
        for path in ("/simulation/", "/simulation?mode=console", "/simulation/start"):
            self.assertEqual(self.call("GET", path)[0], 404)
        code, page, headers = self.call("GET", "/simulation")
        self.assertEqual(code, 200)
        self.assertIn(b'name="panel-mode" content="simulation"', page)
        self.assertNotIn(b'<meta name="control-token"', page)
        self.assertNotIn(self.nonce.encode(), page)
        self.assertNotIn(self.control.encode(), page)
        nonce = re.search(rb'<script nonce="([\w-]+)">', page)[1].decode()
        policy = set(headers["Content-Security-Policy"].split("; "))
        self.assertEqual(policy, {"sandbox allow-scripts", "connect-src 'none'", "img-src data:",
                                  "frame-ancestors 'none'", "base-uri 'none'", "form-action 'none'",
                                  "default-src 'none'", f"script-src 'nonce-{nonce}'", f"style-src 'nonce-{nonce}'"})
        self.assertNotIn(nonce.encode(), self.call("GET", "/simulation")[1])
        self.post("run", {}, headers={"X-Panel-Nonce": nonce}, expected=403)
        self.post("simulation", {}, expected=404)
        self.assertEqual(self.get_nonce(), self.nonce)
        self.assertFalse(self.engine.calls)

    def test_terminal_requires_explicit_authenticated_fixed_target(self):
        body = dict(kind="vm", name="work", confirmed=True)
        with patch.object(web, "open_terminal") as launch:
            self.post("terminal", body, headers={"X-Panel-Write-Token": "wrong"}, expected=403)
            self.post("terminal", body, headers={"Origin": "https://example.org"}, expected=403)
            for change in ({"confirmed": 1}, {"confirmed": False}, {"kind": "shell"}, {"name": "../work"},
                           {"args": []}, {"command": "x"}, {"cwd": "/"}, {"path": "/bin/sh"}):
                self.post("terminal", {**body, **change}, expected=400)
            self.server.checking = True
            self.post("terminal", body, expected=409)
            self.server.checking = False
            self.post("terminal", dict(body, kind="host", name="ny"), expected=409)
            self.assertFalse(self.server.maintaining)
            launch.assert_not_called()

    def test_terminal_script_and_errors(self):
        argv = ["/example/Some User's Folder/$test", "claude"]
        with patch.object(web.subprocess, "run") as run:
            web.open_terminal(argv)
            command = run.call_args.args[0]
            self.assertEqual(command[:2], ["/usr/bin/osascript", "-e"])
            self.assertEqual(shlex.split(command[-1]), argv)
            self.assertNotIn(argv[0], command[2])
            self.assertIn('application id "com.apple.Terminal"', command[2])
            self.assertNotIn("window", command[2])
            self.assertEqual(set(run.call_args.kwargs["env"]), {"HOME", "PATH"})
            for error in (subprocess.CalledProcessError(1, "private"), subprocess.TimeoutExpired("private", 20)):
                run.side_effect = error
                with self.assertRaises(web.RequestError) as caught:
                    web.open_terminal(argv)
                self.assertNotIn("private", str(caught.exception))

    def test_loopback_origin_and_independent_control(self):
        self.assertEqual(self.server.server_address[0], "127.0.0.1")
        self.assertEqual(self.call("GET", "/", headers={"Host": "fake.test"})[0], 403)
        self.assertEqual(self.call("GET", "/", headers={"Sec-Fetch-Site": "cross-site"})[0], 403)
        self.assertEqual(self.call("GET", "/api/status")[0], 404)
        for path in ("/setup.js", "/setup.css", "/api/panel/status"):
            self.assertEqual(self.call("GET", path)[0], 404)
        self.post("dashboard", {"env": "review-test"}, expected=404)
        for header in ({"Origin": "null"}, {"Origin": "https://evil.test"}, {"X-Panel-Nonce": "bad"},
                       {"Host": "fake.test"}, {"Sec-Fetch-Site": "cross-site"}):
            with self.subTest(header=header):
                self.post("catalog", headers=header, expected=403)
        nonce_only = {"Origin": self.server.origin, "Content-Type": "application/json", "X-Panel-Nonce": self.nonce}
        for path in ("catalog", "measure", "local/measure", "preview", "run", "status", "instances", "ready", "panel/status", "panel/vm/start",
                     "panel/summary", "panel/egress", "panel/firefox-audit", "panel/egress/auto/on"):
            with self.subTest(path=path):
                code, _, _ = self.call("POST", f"/api/{path}", b"{}", nonce_only)
                self.assertEqual(code, 403)
        self.post("status", headers={"X-Panel-Write-Token": self.nonce}, expected=403)
        self.assertEqual(self.engine.calls, [])
        self.assertEqual(self.post("catalog")["subscriptions"][0]["nodes"], ["首跳测试"])
        self.assertEqual(self.post("status")["state"], "idle")

    def test_maintenance_ignores_passive_reads_except_target_apply(self):
        self.server.in_use["demo"] = 1
        body = dict(kind="vm", name="demo", remove=False)
        with patch.object(web.maintenance, "preview", return_value=(["demo"],None)):
            ticket = self.post("maintenance/preview", body)["ticket"]
            self.server.active_controls = 1
            self.post("maintenance/preview", body, expected=409)
            self.server.active_controls = 0
        apply = dict(ticket=ticket, confirmed=True)
        with patch.object(web.maintenance, "apply") as operation:
            self.assertIn("读取", self.post("maintenance/apply", apply, expected=409)["error"])
            operation.assert_not_called()
            self.server.in_use.clear()
            self.server.in_use["other"] = 1
            self.post("maintenance/apply", apply)
            operation.assert_called_once()
        self.assertIn("重新", self.post("maintenance/apply", apply, expected=409)["error"])

    def test_accept_context_does_not_block_console_or_revive_ticket(self):
        for action in ("current", "test"):
            with self.subTest(action=action), ThreadPoolExecutor(2) as pool:
                started, release = threading.Event(), threading.Event()
                def read(*args):
                    started.set()
                    release.wait(5)
                    return ("same",)
                subject = ("host", "studio", "before")
                ticket = self.server.issue("accept", subject, ("same",), False, None)
                body = dict(kind="host", name="studio", phase="before", ticket=ticket)
                if action == "test":
                    body["confirmed"] = True
                with patch.object(web.acceptance, "context", side_effect=read), patch.object(web.acceptance, "host_report") as report:
                    task = pool.submit(self.post, "accept/" + action, body, expected=409)
                    try:
                        self.assertTrue(started.wait(2))
                        pool.submit(self.post, "version").result(timeout=2)
                        with self.server.lock:
                            self.server.invalidate_evidence("host", "studio")
                    finally:
                        release.set()
                    task.result()
                    report.assert_not_called()
                self.assertFalse(self.server.checking)

    def test_invalidated_observation_cannot_revoke_new_sampling(self):
        subject = ("host", "studio", "before")
        ticket = self.server.issue("accept", subject, ("old",), False, None)
        body = dict(kind="host", name="studio", phase="before", ticket=ticket)
        newer = ("host", "studio", ("new",), threading.current_thread())
        def changed(*args):
            with self.server.lock:
                self.server.pending_online = newer
            raise web.hosts.Problem("unavailable")
        with patch.object(web.acceptance, "context", side_effect=changed):
            self.post("accept/current", body, expected=409)
        self.assertIs(self.server.pending_online, newer)
        self.assertNotIn(ticket, self.server.tickets)
        self.assertEqual(self.server.host_epoch["studio"], 0)

    def test_link_does_not_hold_global_lock(self):
        started, release = threading.Event(), threading.Event()
        def change(*args):
            started.set()
            release.wait(5)
        ticket = self.server.issue("link", None, False, ())
        with ThreadPoolExecutor(2) as pool, patch.object(web.hosts, "update_link", side_effect=change):
            operation = pool.submit(self.post, "local/link", dict(ticket=ticket, confirmed=True))
            try:
                self.assertTrue(started.wait(2))
                pool.submit(self.post, "instances").result(timeout=2)
                self.post("checkup/scan", expected=409)
            finally:
                release.set()
            self.assertTrue(operation.result()["verified"])
        self.assertFalse(self.server.busy())

    def test_socket_timeout_reports_invalid_request(self):
        with patch.object(web, "load_json", side_effect=web.socket.timeout()):
            self.assertIn("JSON", self.post("catalog", expected=400)["error"])

    def test_body_limits_malformed_json_and_duplicate_headers(self):
        self.post("catalog", raw=b"{}" + b" " * web.MAX_BODY, expected=413)
        for invalid in (b'{"bad":NaN}', b'{"x":1,"x":2}', b'\xff', b"[", b"[]"):
            with self.subTest(invalid=invalid):
                self.post("catalog", raw=invalid, expected=400)
        self.post("catalog", headers={"Content-Type": "text/plain"}, expected=400)
        conn = http.client.HTTPConnection("127.0.0.1", self.server.server_port, timeout=4)
        self.addCleanup(conn.close)
        conn.putrequest("POST", "/api/catalog")
        conn.putheader("Host", self.server.host)
        conn.putheader("Origin", self.server.origin)
        conn.putheader("X-Panel-Nonce", self.nonce)
        conn.putheader("X-Panel-Write-Token", self.control)
        conn.putheader("Content-Type", "application/json")
        conn.putheader("Content-Length", "2")
        conn.endheaders(b"{}")
        self.assertEqual(conn.getresponse().status, 403)
        self.assertEqual(self.engine.calls, [])

    def refuse_ticket(self, req, competing_state):
        env = req["env"]
        ticket = self.server.prepare(req)["ticket"]

        def refuse(*args, **kwargs):
            self.engine.records[env] = dict(state=competing_state, steps=[], deployed=competing_state == "complete")
            progress = engine._progress(env)
            progress["steps"][0]["state"] = "complete"
            return engine._not_started(progress, progress["steps"][1], "请稍后重新预览。")

        with patch.object(self.engine, "run", side_effect=refuse):
            self.post("run", dict(ticket=ticket, maintenance=True), expected=202)
            self.server.thread.join(2)
            self.assertFalse(self.server.thread.is_alive())
        return ticket

    def test_refused_attempt_survives_other_progress_without_changing_instance(self):
        env = "review-test"
        self.deploy(env)
        self.engine.release.set()
        for rebind in (False, True):
            with self.subTest(rebind=rebind):
                req = dict(request_body(), create=False, rebind=rebind)
                self.engine.records[env] = dict(state="complete" if rebind else "failed", steps=[])
                ticket = self.refuse_ticket(req, "running")
                for state in ("running", "failed", "complete"):
                    self.engine.records[env] = dict(state=state, steps=[], deployed=state == "complete")
                    item = next(v for v in self.post("instances")["instances"] if v["env"] == env)
                    self.assertEqual(item["state"], state)
                    self.assertNotIn("rebind_error", item)
                    self.assertEqual(self.post("status", {"env": env})["state"], state)
                    status = self.post("status", {"env": env, "ticket": ticket})
                    self.assertEqual(status["state"], "action_required")
                    self.assertEqual(status["retry"], "rebind" if rebind and state == "complete" else "home")
                    self.assertIn("本次部署未启动", status["error"])
                    self.assertEqual("rebind_error" in status, rebind and state == "complete")
                retry = self.server.prepare(dict(req, rebind=True))["ticket"]
                self.post("run", dict(ticket=retry, maintenance=True), expected=202)
                self.server.thread.join(2)
                self.assertEqual(self.post("status", dict(env=env, ticket=retry))["state"], "complete")
                self.assertEqual(self.post("status", dict(env=env, ticket=ticket))["retry"], "home")

    def test_refused_create_retains_new_name_checks_on_continue(self):
        env = "review-test"
        req = dict(request_body(), create=True, mounts=[])
        body = {k: req[k] for k in ("env", "subscription", "node", "landing", "mounts")}
        def measure(request):
            return dict(request, egress_ip="198.51.100.3", timezone="Europe/Paris", source_digest="a"*64)
        with patch.object(web.guest, "profiles", return_value=self.home / "envs"), \
                patch.object(web.egress, "measure", side_effect=measure):
            refused = self.refuse_ticket(req, "idle")
            attempt = self.post("status", dict(env=env, ticket=refused))
            self.assertEqual(attempt["state"], "action_required")
            self.assertEqual(attempt["retry"], "create")
            self.assertEqual(self.post("instances")["instances"], [])
            self.post("measure", dict(body, create=False), expected=409)
            body["create"] = True
            for state in ("failed", "action_required", "complete"):
                self.engine.records[env] = dict(state=state, steps=[])
                self.assertEqual(self.post("status", dict(env=env, ticket=refused))["retry"], "home")
                self.assertEqual(self.post("status", dict(env=env))["state"], state)
                self.post("measure", body, expected=409)
                self.post("prepare", body, expected=409)
            self.engine.records.pop(env)
            seen = self.post("measure", body)
            seen.pop("meta", None)
            ticket = self.post("prepare", dict(body, seen_exit=seen))["ticket"]
            self.assertTrue(self.engine.calls[-1][1]["create"])
            self.engine.release.set()
            self.post("run", dict(ticket=ticket, maintenance=True), expected=202)
            self.server.thread.join(2)
            self.assertEqual(self.post("status")["state"], "complete")

    def test_create_failure_before_first_write_keeps_create_intent(self):
        req = dict(request_body(), create=True, mounts=[])
        with patch.object(web.guest, "profiles", return_value=self.home / "envs"):
            for error in (None, SetupError("请重新预览。")):
                ticket = self.server.prepare(req)["ticket"]
                self.engine.fingerprint = "b" * 64
                with patch.object(self.engine, "run", wraps=self.engine.run, side_effect=error):
                    self.post("run", dict(ticket=ticket, maintenance=True), expected=202)
                    self.server.thread.join(2)
                attempt = self.post("status", dict(env=req["env"], ticket=ticket))
                self.assertEqual(attempt["retry"], "create")
                self.assertIn(attempt["state"], ("action_required", "failed"))
                self.assertEqual(self.post("status", dict(env=req["env"]))["state"], "idle")

    def test_refused_create_does_not_inherit_competing_complete_record(self):
        with patch.object(web.guest, "profiles", return_value=self.home / "envs"):
            self.refuse_ticket(dict(request_body(), create=True), "complete")
        self.assertIn("本次部署未启动", self.post("status")["error"])
        self.assertEqual(self.server.status("review-test", resolve=False)["state"], "complete")

    def test_rebind_early_failure_keeps_installed_vm_and_retry_after_switch(self):
        env = "review-test"
        self.deploy(env)
        self.engine.records[env] = dict(state="complete", steps=[], deployed=True)
        req = dict(request_body(), create=False, rebind=True)
        self.engine.release.set()
        for failure in ("drift", "exception"):
            with self.subTest(failure=failure):
                ticket = self.server.prepare(req)["ticket"]
                if failure == "drift":
                    self.engine.fingerprint = "b"*64
                with patch.object(self.engine, "run", wraps=self.engine.run,
                                  side_effect=SetupError("请重新预览。") if failure == "exception" else None):
                    self.post("run", dict(ticket=ticket, maintenance=True), expected=202)
                    self.server.thread.join(2)
                other = self.post("preview", dict(request_body(), env="other"))
                self.post("run", dict(ticket=other["ticket"], maintenance=True), expected=202)
                self.server.thread.join(2)
                status = self.post("status", {"env":env})
                self.assertIn(status["state"], ("action_required", "failed"))
                self.assertTrue(status["deployed"])
                self.assertIn("重新预览", status["rebind_error"])
                item = next(v for v in self.post("instances")["instances"] if v["env"] == env)
                self.assertEqual(item["state"], "complete")
                self.assertEqual(item["rebind_error"], status["rebind_error"])
                self.post("panel/status", {"env":env})
                ordinary = self.server.prepare(dict(req, rebind=False))["ticket"]
                self.post("run", dict(ticket=ordinary, maintenance=True), expected=409)
                retry = self.server.prepare(req)["ticket"]
                self.post("run", dict(ticket=retry, maintenance=True), expected=202)
                self.server.thread.join(2)
                done = self.post("status", {"env":env})
                self.assertEqual(done["state"], "complete")
                self.assertNotIn("rebind_error", done)

    def test_run_after_ticket_refuses_other_vm_operation_then_releases(self):
        self.deploy("other")
        self.post("panel/status", {"env":"other"})
        controller = next(iter(self.server.panels.values()))
        ticket = self.post("preview", request_body())["ticket"]
        payload = dict(ticket=ticket, maintenance=True)
        with patch.object(controller, "running", return_value=True):
            self.post("run", payload, expected=409)
        self.assertFalse(self.engine.entered.is_set())
        self.post("run", payload, expected=202)
        self.assertTrue(self.engine.entered.wait(2))
        self.post("panel/status", {"env":"other"})
        self.post("ready", {"env":"other"}, expected=409)
        self.post("run", payload, expected=202)
        self.engine.release.set()
        self.server.thread.join(2)
        self.post("ready", {"env":"other"})

    def test_run_after_ticket_refuses_other_vm_check_and_allows_passive_view(self):
        self.deploy("other")
        ticket = self.post("preview", request_body())["ticket"]
        payload = dict(ticket=ticket, maintenance=True)
        for path, expected in (("ready", 409), ("panel/status", 202)):
            entered, release = threading.Event(), threading.Event()
            def wait_for_run(*args, **kwargs):
                entered.set()
                release.wait(3)
                return {"readiness":"unverified"} if path == "ready" else (200, {"checks":{}})
            if path == "ready":
                blocked = patch.object(self.server, "ready", side_effect=wait_for_run)
            else:
                blocked = patch.object(next(iter(self.server.panels.values())), "dispatch", side_effect=wait_for_run)
            with blocked, ThreadPoolExecutor(max_workers=1) as pool:
                response = pool.submit(self.post, path, {"env":"other"})
                try:
                    self.assertTrue(entered.wait(2))
                    self.post("run", payload, expected=expected)
                finally:
                    release.set()
                response.result()
        self.engine.release.set()
        self.server.thread.join(2)

    def test_run_after_ticket_detects_residual_directory_and_ledger_as_conflict(self):
        req = dict(request_body(), create=True)
        with patch.object(web.guest, "profiles", return_value=self.home / "envs"):
            for path in (self.home / "envs" / req["env"], self.root / "vm-setup" / req["env"]):
                ticket = self.server.prepare(req)["ticket"]
                path.mkdir(mode=0o700, parents=True)
                path.parent.chmod(0o700)
                (path / "residual").write_text("unchanged")
                self.post("run", dict(ticket=ticket, maintenance=True), expected=409)
                self.assertEqual((path / "residual").read_text(), "unchanged")
                (path / "residual").unlink()
                path.rmdir()
        self.assertFalse(self.engine.entered.is_set())

    def test_new_vm_record_expires_exception_even_after_switch(self):
        self.server.job = dict(env="demo", running=True, ticket="fixture")
        with patch.object(self.engine, "run", side_effect=SetupError("请重新预览。")):
            self.server.run({"env":"demo"}, {})
        status = lambda: self.server.status("demo", resolve=False)
        self.assertEqual(status()["state"], "failed")
        self.engine.records["demo"] = dict(state="complete", steps=[], deployed=True)
        self.assertEqual(status()["state"], "complete")
        self.assertEqual(self.server.job["ticket"], "fixture")
        self.server.job = dict(env="other", running=False)
        self.engine.records.pop("demo")
        self.assertEqual(status()["state"], "idle")

    def test_early_failure_survives_other_environment(self):
        req = request_body()
        preview = self.post("preview", req)
        self.engine.fingerprint = "b"*64
        self.post("run", {"ticket":preview["ticket"], "maintenance":True}, expected=202)
        self.server.thread.join(2)
        preview = self.post("preview", dict(req, env="second"))
        self.engine.release.set()
        self.post("run", {"ticket":preview["ticket"], "maintenance":True}, expected=202)
        self.server.thread.join(2)
        self.assertEqual(self.post("status", {"env":req["env"]})["state"], "action_required")
        self.assertIn(req["env"], {v["env"] for v in self.post("instances")["instances"]})

    def test_create_checks_before_measure_again_at_run_and_allows_early_retry(self):
        body = {k: v for k, v in request_body().items() if k in ("env", "subscription", "node", "landing")}
        body.update(mounts=[], create=True)
        env = body["env"]
        def measure(request):
            return dict(request, egress_ip="198.51.100.3", timezone="Europe/Paris", source_digest="a"*64)
        with patch.object(web.guest, "profiles", return_value=self.home / "envs"), \
                patch.object(web.egress, "measure", side_effect=measure) as probe:
            self.post("measure", dict(body, create="false"), expected=400)
            self.post("measure", dict(body, rebind=True), expected=400)
            self.post("measure", dict(body, create=False), expected=409)
            probe.assert_not_called()
            ticket = self.post("prepare", body)["ticket"]
            self.assertTrue(self.engine.calls[-1][1]["create"])
            path = self.root / "vm-setup" / env
            path.mkdir(parents=True, mode=0o700)
            path.parent.chmod(0o700)
            (path / "status.json").write_text("old")
            self.post("run", {"ticket":ticket, "maintenance":True}, expected=409)
            self.assertEqual((path / "status.json").read_text(), "old")
            (path / "status.json").unlink()
            path.rmdir()
            self.server.job = {"env":env, "running":False, "ticket":"old", "error":"未完成"}
            self.post("measure", body, expected=409)
            self.post("prepare", dict(body, create=False))
            self.assertFalse(self.engine.calls[-1][1]["create"])
            self.assertEqual(probe.call_count, 2)

    def test_exit_measurement_is_read_only_and_prepare_rechecks_both_targets(self):
        body = {k: v for k, v in request_body().items() if k in ("env", "subscription", "node", "landing")}
        body["mounts"] = []
        meta = {"country":"FR", "city":"Paris", "loc":"48.86,2.35"}
        seen = {"egress_ip":"198.51.100.3", "timezone":"Europe/Paris"}
        def measure(request):
            return dict(request, **seen, meta=meta, source_digest="a" * 64)
        with patch.object(web.local, "dependencies", return_value=[]), \
                patch.object(web.egress, "measure", side_effect=measure) as probe, patch.object(web.local, "plan") as plan:
            for prefix, payload in (("", body), ("local/", dict(body, resume=False))):
                path = prefix + "measure"
                self.post(path, dict(body, egress_ip="198.51.100.3"), expected=400)
                self.post(path, dict(body, mounts=["/tmp/share"]), expected=400)
                self.assertEqual(self.post(path, body), dict(seen, meta=meta))
                changed = dict(seen, timezone="Europe/London")
                drift = self.post(prefix + "prepare", dict(payload, seen_exit=changed), expected=409)
                self.assertTrue(drift["changed"])
                self.assertFalse(self.server.checking)
                self.assertFalse(self.server.tickets)
            self.assertEqual(probe.call_count, 4)
            self.assertEqual(self.engine.calls, [])
            plan.assert_not_called()
            self.post("prepare", dict(body, seen_exit=seen))
            self.assertEqual(probe.call_count, 5)
            self.assertNotIn("meta", self.engine.calls[-1][1])
            self.assertNotIn("seen_exit", self.engine.calls[-1][1])

    def test_automatic_preflight_only_accepts_server_measurements(self):
        body = {k: v for k, v in request_body().items() if k in ("env", "subscription", "node", "landing")}
        body["mounts"] = []
        body["landing"]["server"] = "gateway.example"
        measured = dict(body, egress_ip="198.51.100.3", timezone="Europe/Paris", source_digest="a"*64,
                        landing=dict(body["landing"], server="192.0.2.33"))
        with patch.object(web.egress, "measure", return_value=measured) as probe:
            for key in ("egress_ip", "timezone", "source_digest", "route"):
                self.post("prepare", {**body, key: "forged"}, expected=400)
            probe.assert_not_called()
            data = self.post("prepare", body)
            self.assertEqual(data["timezone"], "Europe/Paris")
            self.assertEqual(data["egress_ip"], "198.51.100.3")
            self.assertNotIn(LANDING_VALUE, json.dumps(data))
            self.assertEqual(self.engine.calls[-1][1], measured)
            with patch.object(web.local, "dependencies", return_value=[]), \
                    patch.object(web.local, "plan", return_value=(web.local.InstallOnly({"action":"publish"}), None)) as plan:
                data = self.post("local/prepare", dict(body, resume=False))
                self.assertEqual(plan.call_args.args[0]["route"], measured)
                self.assertNotIn(LANDING_VALUE, json.dumps(data))
            probe.side_effect = SetupError("检测失败")
            self.post("prepare", body, expected=422)
            self.assertFalse(self.server.checking)

    def test_subscription_gate_and_offline_preview(self):
        self.engine.available = False
        failure = self.post("catalog", expected=422)
        self.assertIn("本地缓存", failure["error"])
        self.post("preview", request_body(), expected=422)
        self.post("run", {"ticket": "forged", "maintenance": True}, expected=409)
        self.assertTrue(all(call[0] == "catalog" for call in self.engine.calls))
        self.engine.available = True
        catalog = self.post("catalog", {"subscription_file": "/tmp/test-subscription.yaml"})
        self.assertEqual(catalog["subscriptions"][0]["nodes"], ["首跳测试"])
        self.assertNotIn(CATALOG_VALUE, json.dumps(catalog))
        preview = self.post("preview", request_body())
        self.assertTrue(preview["requires_maintenance"])
        self.assertIn("18080", preview["summary"])
        self.assertEqual(preview["landing_server"], "192.0.2.33")
        self.assertNotIn(LANDING_VALUE, json.dumps(preview))
        self.assertNotIn("fingerprint", preview)
        self.assertEqual(self.engine.calls[-1][0], "preview")
        self.assertFalse(self.engine.calls[-1][1]["maintenance"])
        self.assertEqual(self.engine.records, {})

    def test_hold_confirm_progress_refresh_idempotency_and_safe_retry(self):
        self.engine.fail_once = True
        preview = self.post("preview", request_body())
        confirm = {"ticket": preview["ticket"], "maintenance": True}
        self.post("run", {**confirm, "maintenance": False}, expected=409)
        self.assertEqual(self.post("run", confirm, expected=202), {"env": "review-test"})
        self.assertTrue(self.engine.entered.wait(2))
        self.assertEqual(self.post("status")["state"], "running")
        self.assertTrue(self.get_nonce() == self.nonce)
        self.assertEqual(self.post("status")["env"], "review-test")
        self.post("run", confirm, expected=202)
        another = self.post("preview", request_body())
        self.post("run", {**confirm, "ticket": another["ticket"]}, expected=409)
        self.engine.release.set()
        self.server.thread.join(2)
        failed = self.post("status")
        self.assertEqual(failed["state"], "failed")
        self.assertIn("首跳未通过", failed["steps"][0]["message"])
        for secret in ("output-secret", "private-link", "record-secret", LANDING_VALUE):
            self.assertNotIn(secret, json.dumps(failed))
        self.post("run", confirm, expected=202)
        self.assertEqual(sum(call[0] == "run" for call in self.engine.calls), 1)
        retry = self.post("preview", request_body())
        self.post("run", {**confirm, "ticket": retry["ticket"]}, expected=202)
        self.server.thread.join(2)
        complete = self.post("status", {"env": "review-test"})
        self.assertEqual(complete["state"], "complete")
        self.assertTrue(complete["deployed"])
        self.assertEqual(complete["readiness"], "unverified")
        self.assertEqual(complete["login"], "unverified")

    def test_confirmed_preview_drift_with_previous_deployment_record(self):
        env = request_body()["env"]
        self.engine.records[env] = {"state": "complete", "steps": []}
        preview = self.post("preview", request_body())
        self.engine.fingerprint = "b" * 64
        self.post("run", {"ticket": preview["ticket"], "maintenance": True}, expected=202)
        self.server.thread.join(2)
        status = self.post("status")
        self.assertEqual(status["state"], "action_required")
        self.assertIn("重新预览", status["steps"][0]["message"])
        self.assertFalse(status["deployed"])
        self.assertFalse(self.engine.entered.is_set())

    def test_existing_vm_maintenance_can_be_confirmed_without_clash_change(self):
        self.engine.maintenance = False
        self.engine.release.set()
        preview = self.post("preview", request_body())
        self.assertFalse(preview["requires_maintenance"])
        self.post("run", {"ticket": preview["ticket"], "maintenance": True}, expected=202)
        self.server.thread.join(2)
        started = next(call[1] for call in self.engine.calls if call[0] == "run")
        self.assertTrue(started["maintenance"])
        self.assertEqual(self.post("status")["state"], "complete")

    def test_recover_persisted_progress_by_instance(self):
        env = request_body()["env"]
        self.engine.records[env] = {"state": "action_required", "steps": [
            {"id": "network", "label": "配置网络", "state": "action_required", "message": "上次部署已中断。"}
        ]}
        self.assertIsNone(self.server.job)
        self.assertEqual(self.post("status", {"env": env})["state"], "action_required")
        self.post("status", {"env": "../other"}, expected=400)

    def test_unexpected_errors_and_routes_use_fixed_messages(self):
        log = io.StringIO()
        with redirect_stderr(log), patch.object(self.engine, "preview", side_effect=RuntimeError("preview-secret")):
            returned = self.post("preview", request_body(), expected=422)
            self.assertNotIn("preview-secret", json.dumps(returned))
            self.assertEqual(self.call("INVALID-request-secret", "/url-secret")[0], 501)
            self.assertEqual(self.call("GET", "/../url-secret")[0], 404)
        self.assertEqual(log.getvalue(), "")

    def deploy(self, env, name=None, *, ready=False):
        directory = self.root / (name or env + "-vm")
        directory.mkdir(mode=0o700, parents=True)
        config = directory / "env.sh"
        config.write_text(
            f'ENV_NAME="{env}" # synthetic\nSTATE_DIR="$HOME/DevTools/state/{directory.name}"\n'
            f'LIMA_BIN="${{HOME}}/DevTools/state/{directory.name}/asvm-limactl"\n'
            f'LIMA_HOME="$HOME/.lima"\nLIMA_INSTANCE={env}-lima\n'
        )
        config.chmod(0o600)
        report = dict(ready_report(ready), private="hidden")
        self.script(directory / "ctl.sh", f"""
case "$*" in
    "status --json") echo '{{"environment":"{env}","checks":{{}}}}' ;;
    "ready --json") echo '{json.dumps(report)}'; exit {0 if ready else 1} ;;
    vm-start) exec /bin/sleep 30 ;;
    vm-stop) exit 0 ;;
    *) exit 2 ;;
esac
""")
        self.script(directory / "asvm-limactl", f"""
[ "$*" = 'list --format {{{{.Status}}}} {env}-lima' ] || exit 1
echo Running
""")
        self.script(directory / "open-claude-browser.sh", f"""
[ "$*" = '--egress-json' ] || exit 1
echo '{{"status":"pass","source":"{env}"}}'
""")
        return directory

    def script(self, path, body):
        path.write_text("#!/bin/sh\nset -eu\n" + body)
        path.chmod(0o700)

    def test_host_deployment_excludes_active_vm_controls_in_both_directions(self):
        self.deploy("demo")
        env = {"env": "demo"}
        self.post("panel/status", env)
        controller = next(iter(self.server.panels.values()))
        plan = SimpleNamespace(public={"maintenance": True}, host=None)
        run = {"ticket": self.server.issue("local", {}, plan), "maintenance": True}
        entered, release = threading.Event(), threading.Event()

        def hold(*args):
            entered.set()
            self.assertTrue(release.wait(5))
            return {"readiness": "unverified"}

        with patch.object(controller, "running", return_value=True):
            self.post("local/run", run, expected=409)
        with ThreadPoolExecutor(1) as pool, patch.object(self.server, "ready", side_effect=hold):
            task = pool.submit(self.post, "ready", env)
            try:
                self.assertTrue(entered.wait(2))
                self.post("local/run", run, expected=409)
            finally:
                release.set()
            task.result()
        entered.clear()
        release.clear()
        with patch.object(web.local, "run", side_effect=hold) as deploy:
            self.post("local/run", run, expected=202)
            try:
                self.assertTrue(entered.wait(2))
                self.post("local/run", run, expected=202)
                for path in ("ready", "panel/vm/start", "panel/vm/stop", "panel/egress", "panel/firefox-audit"):
                    self.assertEqual(self.post(path, env, expected=409)["error"], "host_deployment_in_progress")
                for path in ("panel/summary", "panel/operation", "panel/status"):
                    self.post(path, env)
            finally:
                release.set()
                self.server.thread.join(2)
            deploy.assert_called_once()
        self.post("ready", env)

    def test_managed_old_controller_cannot_report_cli_ready(self):
        self.deploy("old", ready=True)
        with patch.object(web.maintenance, "managed", return_value=True):
            self.post("ready", {"env":"old"}, expected=409)
            checks = self.post("panel/status", {"env":"old"})["checks"]
            self.assertEqual(checks["claude_binary"], {"status":"unknown", "outdated":True})

    def test_deployment_evidence_is_optional_filtered_and_separate_from_readiness(self):
        self.deploy("demo")
        evidence = dict(deployed_version="2.1.345", verified_at="2026-12-13T10:20:30Z")
        record = dict(state="complete", steps=[], deployed=True, readiness="ready", **evidence)
        self.engine.records["demo"] = record

        def results():
            return self.post("status", {"env": "demo"}), self.post("instances")["instances"][0]

        for row in results():
            self.assertEqual({k: row[k] for k in evidence}, evidence)
            self.assertNotIn("checked_at", row)
            self.assertEqual(row["readiness"], "unverified")
        for change in (dict(state="failed"), dict(state="running"), dict(deployed=False),
                       dict(deployed_version="2.1.3\nprivate", verified_at="2026-13-32T10:20:30Z"),
                       dict(deployed_version=True, verified_at=["private"])):
            self.engine.records["demo"] = {**record, **change}
            for row in results():
                self.assertFalse(row.keys() & evidence.keys())
        self.engine.records["demo"] = record
        self.server.job = dict(env="demo", running=True)
        for row in results():
            self.assertFalse(row.keys() & evidence.keys())

    def test_other_vm_can_be_viewed_but_not_changed_during_deployment(self):
        self.deploy("legacy", "custom folder")
        self.server.job = dict(env="second", running=True)
        self.post("panel/status", {"env":"legacy"})
        self.post("panel/vm/start", {"env":"legacy"}, expected=409)

    def test_discover_and_control_legacy_without_wizard_or_pairing(self):
        old = self.deploy("legacy", "custom folder")
        new = self.deploy("review-test")
        self.script(new / "pair-orca", "exit 1")
        self.engine.records["review-test"] = {"state": "complete", "steps": []}
        with patch.object(web.subprocess, "Popen", side_effect=AssertionError):
            rows = self.post("instances")["instances"]
        self.assertEqual(rows, [
            {"env": "legacy", "state": "idle", "deployed": True,
             "readiness": "unverified", "login": "unverified"},
            {"env": "review-test", "state": "complete", "deployed": True,
             "readiness": "unverified", "login": "unverified"},
        ])
        self.assertEqual(self.engine.calls, [])
        target = {"env": "legacy"}
        self.assertEqual(self.post("panel/status", target)["environment"], "legacy")
        (old / "guest-firefox-audit.py").write_text(
            "import json, sys\nfrom pathlib import Path\n"
            "assert sys.argv[1:] == ['--mode', 'local', str(Path(__file__).parent)]\n"
            "print(json.dumps({'status': 'pass'}))\n"
        )
        self.assertEqual(self.post("panel/firefox-audit", target)["status"], "pass")
        self.assertEqual(self.post("ready", target)["readiness"], "failed")
        self.assertEqual(self.post("status", target)["readiness"], "failed")
        self.assertEqual(self.post("instances")["instances"][0]["readiness"], "failed")
        self.assertEqual(self.post("instances")["instances"][1]["readiness"], "unverified")
        self.post("pair", {**target, "confirmed":True}, expected=404)
        self.post("panel/pair-orca", target, expected=404)
        self.post("ready", {**target, "path": str(old)}, expected=400)
        self.post("instances", target, expected=400)
        self.post("panel/vm/start", {**target, "command": "vm-stop"}, expected=400)
        self.post("panel/status", {"env": "../legacy"}, expected=400)
        self.post("panel/status", {"env": "other"}, expected=409)
        self.post("panel/status?env=other", target, expected=404)

    def test_instance_locks_history_and_shutdown_are_isolated(self):
        first = self.deploy("first")
        second = self.deploy("second")
        a, b = {"env": "first"}, {"env": "second"}
        self.post("panel/egress/auto/off", a)
        self.assertTrue((first / ".dashboard-egress-manual").exists())
        self.assertEqual(self.post("panel/egress", a)["source"], "first")
        self.assertEqual(self.post("panel/status", a)["last_egress"]["source"], "first")
        other = self.post("panel/status", b)
        self.assertTrue(other["panel"]["auto_egress"])
        self.assertNotIn("last_egress", other)
        self.assertFalse((second / ".dashboard-egress-last.json").exists())
        with (second / ".vm-lifecycle.lock").open("w") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            self.assertTrue(self.post("panel/summary", b)["external_lock"])
            self.post("panel/vm/stop", b, expected=409)
            op = self.post("panel/vm/start", a, expected=202)["operation"]
            self.post("panel/vm/start", a, expected=409)
            self.assertEqual(self.post("panel/summary", a)["operation"]["id"], op["id"])
            self.post("panel/egress", a, expected=409)
            self.assertIsNone(self.post("panel/operation", b)["operation"])
        self.post("panel/vm/stop", b, expected=202)
        self.server.shutdown()
        self.server.server_close()
        states = {env: controller.operation()["operation"]["state"]
                  for (env, _), controller in self.server.panels.items()}
        self.assertEqual(states, {"first": "failed", "second": "succeeded"})
        for directory in (first, second):
            with (directory / ".vm-lifecycle.lock").open() as lock:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)

    def test_summary_only_calls_local_lima_and_degrades_without_disabling_detail(self):
        directory = self.deploy("summary")
        target = {"env": "summary"}
        with patch.object(web.subprocess, "run", wraps=subprocess.run) as run:
            self.assertEqual(self.post("panel/summary", target),
                             {"vm": "Running", "operation": None, "external_lock": False, "readiness": "unverified"})
            self.assertEqual(run.call_count, 1)
            self.assertEqual(run.call_args.args[0], [str(directory / "asvm-limactl"), "list",
                                                     "--format", "{{.Status}}", "summary-lima"])
        self.script(directory / "asvm-limactl", "echo private-value")
        self.assertEqual(self.post("panel/summary", target)["vm"], "unknown")
        (directory / "asvm-limactl").unlink()
        self.assertEqual(self.post("panel/summary", target)["vm"], "unknown")
        self.assertEqual(self.post("panel/status", target)["environment"], "summary")
        config = directory / "env.sh"
        fixed = self.home / "DevTools/containers/lima/2.3.0/bin/limactl"
        fixed.parent.mkdir(parents=True)
        self.script(fixed, "echo Stopped")
        current = fixed.parents[2] / "current"
        current.symlink_to(fixed.parents[1])
        prefix = config.read_text().replace("${HOME}/DevTools/state/summary-vm/asvm-limactl", str(current / "bin/limactl"))
        config.write_text(prefix)
        self.assertEqual(self.post("panel/summary", target)["vm"], "Stopped")
        config.write_text(prefix.replace(str(current / "bin/limactl"), "/bin/sh"))
        with patch.object(web.subprocess, "run", side_effect=AssertionError):
            self.assertEqual(self.post("panel/summary", target)["vm"], "unknown")

    def test_ready_is_bound_to_target_and_external_lifecycle(self):
        directory = self.deploy("old", ready=True)
        self.deploy("other", ready=True)
        target = {"env": "old"}
        lock = directory / ".vm-lifecycle.lock"
        self.engine.records["old"] = {"state": "complete", "steps": [], "readiness": "ready"}
        self.assertEqual(self.post("status", target)["readiness"], "unverified")
        lock.write_text("2\n")
        with patch.object(web.subprocess, "run", side_effect=AssertionError):
            self.assertEqual(self.post("status", target)["readiness"], "unverified")
            self.assertEqual(self.post("instances")["instances"][0]["readiness"], "unverified")
        self.assertEqual(self.post("panel/summary", target)["readiness"], "unverified")
        for name in ("old", "other"):
            self.assertEqual(self.post("ready", {"env": name})["readiness"], "ready")
        self.assertEqual(self.post("panel/summary", target)["readiness"], "ready")
        lock.write_text("6\n")
        self.assertEqual(self.post("status", target)["readiness"], "unverified")
        self.assertEqual([i["readiness"] for i in self.post("instances")["instances"]], ["unverified", "ready"])
        self.assertEqual(self.post("ready", target)["readiness"], "ready")
        with lock.open() as handle:
            fcntl.flock(handle, fcntl.LOCK_EX)
            summary = self.post("panel/summary", target)
            self.assertTrue(summary["external_lock"])
            self.assertEqual(summary["readiness"], "unverified")
            with patch.object(web.subprocess, "run", side_effect=AssertionError):
                self.assertEqual(self.post("ready", target)["readiness"], "unverified")
        self.assertEqual(self.post("ready", target)["readiness"], "ready")
        config = directory / "env.sh"
        config.write_text(config.read_text().replace("old-lima", "replacement"))
        self.assertEqual(self.post("instances")["instances"][0]["readiness"], "unverified")

    def test_observed_stop_invalidates_readiness_even_without_an_epoch(self):
        directory = self.deploy("legacy", ready=True)
        target = {"env": "legacy"}
        self.assertEqual(self.post("ready", target)["readiness"], "ready")
        self.script(directory / "asvm-limactl", "echo Stopped")
        self.assertEqual(self.post("panel/summary", target)["readiness"], "unverified")
        self.assertEqual(self.post("ready", target)["readiness"], "unverified")
        self.script(directory / "asvm-limactl", "echo Running")
        self.assertEqual(self.post("panel/summary", target)["readiness"], "unverified")
        (directory / "asvm-limactl").unlink()
        self.assertEqual(self.post("ready", target)["readiness"], "unverified")
        summary = self.post("panel/summary", target)
        self.assertEqual((summary["vm"], summary["readiness"]), ("unknown", "unverified"))
        self.script(directory / "ctl.sh", """echo '{"checks":{"vm":{"status":"stopped"}}}'""")
        self.post("panel/status", target)
        self.assertEqual(self.post("instances")["instances"][0]["readiness"], "unverified")

    def test_stop_does_not_wait_for_or_accept_late_readiness(self):
        self.deploy("first", ready=True)
        target = {"env": "first"}
        entered, release = threading.Event(), threading.Event()
        run = subprocess.run

        def delay_ready(command, **kwargs):
            result = run(command, **kwargs)
            if command[1] == "ready":
                entered.set()
                self.assertTrue(release.wait(5))
            return result

        with patch.object(web.subprocess, "run", side_effect=delay_ready), ThreadPoolExecutor(1) as worker:
            late = worker.submit(self.post, "ready", target)
            try:
                self.assertTrue(entered.wait(2))
                self.post("panel/vm/stop", target, expected=202)
            finally:
                release.set()
            self.assertEqual(late.result(timeout=2), {"readiness": "unverified"})
        self.assertEqual(self.post("panel/summary", target)["readiness"], "unverified")
        self.assertEqual(self.post("instances")["instances"][0]["readiness"], "unverified")

    def test_external_restart_during_ready_discards_the_result(self):
        directory = self.deploy("first", ready=True)
        target = {"env": "first"}
        lock = directory / ".vm-lifecycle.lock"
        lock.write_text("2\n")
        run = subprocess.run

        def restart(command, **kwargs):
            result = run(command, **kwargs)
            if command[1] == "ready":
                lock.write_text("6\n")
            return result

        with patch.object(web.subprocess, "run", side_effect=restart):
            self.assertEqual(self.post("ready", target)["readiness"], "unverified")
        self.assertEqual(self.post("status", target)["readiness"], "unverified")
        self.assertEqual(self.post("ready", target)["readiness"], "ready")
        self.post("panel/vm/start", target, expected=202)
        self.assertEqual(self.post("panel/summary", target)["readiness"], "unverified")

    def test_revalidate_and_reject_ambiguous_or_unsafe_targets(self):
        directory = self.deploy("legacy", "original")
        target = {"env": "legacy"}
        self.post("panel/operation", target)
        duplicate = self.deploy("legacy", "duplicate")
        self.post("panel/vm/start", target, expected=409)
        alias = duplicate / "env.sh"
        alias.write_text(alias.read_text().replace('ENV_NAME="legacy"', 'ENV_NAME="alias"'))
        self.assertEqual(self.post("instances")["instances"], [])
        (duplicate / "ctl.sh").unlink()
        (self.root / "linked").symlink_to(directory)
        self.post("panel/operation", target)
        directory.chmod(0o777)
        self.post("panel/status", target, expected=409)
        directory.chmod(0o700)
        self.root.chmod(0o777)
        self.post("ready", target, expected=409)
        self.root.chmod(0o700)
        for name in ("env.sh", "ctl.sh", "status-panel.py", "open-claude-browser.sh", "guest-firefox-audit.py"):
            with self.subTest(name=name):
                path = directory / name
                saved = directory / "saved"
                if path.exists():
                    path.rename(saved)
                path.symlink_to("/bin/sh")
                self.post("panel/status", target, expected=409)
                path.unlink()
                if saved.exists():
                    saved.rename(path)
        config = directory / "env.sh"
        original = config.read_text()
        for extra in ("ENV_NAME=other", f'VALUE="$(touch {self.home}/executed)"', "exec /bin/false"):
            config.write_text(original + extra + "\n")
            self.assertEqual(self.post("instances")["instances"], [])
            self.post("ready", target, expected=409)
        self.assertFalse((self.home / "executed").exists())
        config.write_text(original.replace("original", "different"))
        self.post("panel/status", target, expected=409)

    def test_persisted_unfinished_task_and_active_deployment_block_controls(self):
        self.server.engine = engine
        directory = engine._directory("interrupted", create=True)
        engine._write_progress(directory, engine._progress("interrupted", "running"))
        saved = self.post("instances")["instances"]
        self.assertEqual([(row["env"], row["state"], row["deployed"]) for row in saved],
                         [("interrupted", "action_required", False)])
        self.server.engine = self.engine
        self.deploy("review-test")
        self.deploy("other")
        ticket = self.post("preview", request_body())["ticket"]
        self.post("run", {"ticket": ticket, "maintenance": True}, expected=202)
        self.assertTrue(self.engine.entered.wait(2))
        rows = self.post("instances")["instances"]
        self.assertFalse(next(row["deployed"] for row in rows if row["env"] == "review-test"))
        for path in ("panel/vm/start", "panel/egress", "ready"):
            self.post(path, {"env": "review-test"}, expected=409)
        self.post("panel/status", {"env": "other"})

    def test_install_lock_covers_command_line_deploy_and_asynchronous_lifecycle(self):
        env = "review-test"
        target = {"env": env}
        self.deploy(env)
        ledger = engine._directory(env, create=True)
        with engine._instance_lock(ledger, create=True) as acquired:
            self.assertTrue(acquired)
            self.post("panel/vm/start", target, expected=409)
        self.post("panel/vm/start", target, expected=202)
        with engine._instance_lock(ledger, create=True) as acquired:
            self.assertFalse(acquired)
        ticket = self.post("preview", request_body())["ticket"]
        self.post("run", {"ticket": ticket, "maintenance": True}, expected=409)
        self.server.shutdown()
        self.server.server_close()
        with engine._instance_lock(ledger, create=True) as acquired:
            self.assertTrue(acquired)

    def test_web_deployment_excludes_collector(self):
        body = request_body()
        self.post("preview", {**body, "agentspeed": True}, expected=400)
        self.post("preview", body)
        self.assertNotIn("agentspeed", self.engine.calls[-1][1])
        del body["agentspeed"]
        self.post("preview", body)
        self.assertNotIn("agentspeed", self.engine.calls[-1][1])

    def test_landing_yaml_and_json_import_and_assets_contract(self):
        body = request_body()
        del body["landing"]
        body["landing_import"] = f"proxies:\n  - type: socks5\n    server: 192.0.2.33\n    port: 1080\n    password: {LANDING_VALUE}\n"
        body["assets"] = {"mihomo": {"path": "/tmp/generated-package", "sha256": "0" * 64}}
        self.post("preview", body)
        self.assertEqual(self.engine.calls[-1][1]["landing"]["password"], LANDING_VALUE)
        self.assertEqual(self.engine.calls[-1][1]["assets"], body["assets"])
        body["landing_import"] = json.dumps([request_body()["landing"]])
        self.post("preview", body)
        self.post("preview", {**body, "assets": {"mihomo": "/tmp/wrong-shape"}}, expected=400)
        self.post("preview", {**body, "landing_import": "---\ntype: socks5\n---\ntype: http\n"}, expected=400)
        for bad in ("dialer-proxy", "rules", "tun", "mptcp"):
            landing = dict(request_body()["landing"], **{bad: "forbidden-secret"})
            result = self.post("preview", {**request_body(), "landing": landing}, expected=400)
            self.assertNotIn("forbidden-secret", json.dumps(result))
        for bad in (body["landing_import"] * 2, "type: &a socks5\nother: *a\n", "type: socks5\ntype: http\n"):
            self.post("preview", {**body, "landing_import": bad}, expected=400)


if __name__ == "__main__":
    unittest.main()
