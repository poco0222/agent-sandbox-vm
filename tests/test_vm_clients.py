"""Client-bound VM flow with disposable controllers, HTTP listeners and instance state."""
from contextlib import redirect_stdout
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import io
import json
import os
from pathlib import Path
import secrets
import socket
import socketserver
import subprocess
import sys
from unittest.mock import patch
import uuid

from test_vm_flow import serving
from test_vm_web import ConsoleTestCase
from vmsetup import engine, guest, network, web
from vmsetup.network_probe import panel


IP = "8.8.4.4"
NODE = "首跳 A"
RULE = dict(type="IPCIDR", payload=IP + "/32", proxy=NODE)
TARGET = f"CONNECT {IP}:443 HTTP/1.1\r\n\r\n".encode()


class ClientTests(ConsoleTestCase):
    def use(self, ctx):
        value = ctx.__enter__()
        self.addCleanup(ctx.__exit__, None, None, None)
        return value

    def setUp(self):
        super().setUp()
        self.server.engine = engine
        self.key = secrets.token_hex(20)
        self.rules = [RULE]
        self.node_id = str(uuid.uuid4())
        self.active = []
        self.mode = "rule"
        self.direct = self.anonymous = False
        self.received = []
        self.authenticated = 0
        fixture = self

        class Proxy(socketserver.StreamRequestHandler):
            def handle(self):
                self.connection.settimeout(4)
                line = self.rfile.readline(256)
                while self.rfile.readline(256) not in (b"\r\n", b""):
                    pass
                fixture.received.append(line)
                row = dict(id=str(uuid.uuid4()), metadata=dict(sourceIP="127.0.0.1", sourcePort=self.client_address[1],
                                         inboundIP="127.0.0.1", inboundPort=fixture.proxy_port, destinationIP=IP,
                                         destinationPort="443", network="tcp", type="HTTPS"),
                           chains=["DIRECT" if fixture.direct else NODE], rule="IPCIDR", rulePayload=IP + "/32")
                fixture.active.append(row)
                try:
                    self.connection.sendall(b"HTTP/1.1 200 OK\r\n\r\n")
                    if self.rfile.read(1) == b"x":
                        self.connection.sendall(b"y")
                finally:
                    fixture.active.remove(row)

        class Control(BaseHTTPRequestHandler):
            def log_message(self, *_args):
                pass

            def do_GET(self):
                if not fixture.anonymous and self.headers.get("Authorization") != "Bearer " + fixture.key:
                    self.send_error(401)
                    return
                fixture.authenticated += 1
                records = {
                    "/configs": {"mode": fixture.mode, "mixed-port": fixture.proxy_port, "allow-lan": False},
                    "/rules": {"rules": fixture.rules},
                    "/proxies": {"proxies": {
                        NODE: {"name": NODE, "type": "Http", "id": fixture.node_id, "dialer-proxy": ""},
                        "组": {"name": "组", "type": "Selector", "now": NODE},
                        "DIRECT": {"type": "Direct"},
                        "unsafe": {"name": "unsafe", "type": "Http", "id": fixture.node_id, "dialer-proxy": "a"},
                        "token="+fixture.key: {},
                    }},
                    "/connections": {"connections": fixture.active},
                }
                data = json.dumps(records[self.path]).encode()
                self.send_response(200)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

        self.proxy_port = self.use(serving(socketserver.ThreadingTCPServer(("127.0.0.1", 0), Proxy))).server_address[1]
        self.control_port = self.use(serving(ThreadingHTTPServer(("127.0.0.1", 0), Control))).server_port
        self.use(patch.dict(panel.CLIENT_PORTS, {key: (self.control_port,) for key in panel.CLIENTS}))
        self.discovery, self.ownership = panel.running_clients, panel._check_owner
        self.apps = {key: (42, Path("/Applications/fixture")) for key in panel.CLIENTS}
        self.use(patch.object(panel, "running_clients", return_value=self.apps))
        self.owner = self.use(patch.object(panel, "_check_owner"))
        self.use(patch.object(network, "catalog_sources", side_effect=AssertionError("subscription read")))
        self.use(patch.object(guest.clash, "installed_mihomo", side_effect=AssertionError("Verge dependency")))
        self.use(patch.object(guest, "profiles", return_value=self.home / "instances"))
        self.use(patch.object(guest, "offline_landing"))
        self.use(patch.object(web.egress, "fetch", side_effect=self.measure))

    def measure(self, proxies, url, *, guarded):
        self.assertTrue(guarded)
        first, last = proxies
        self.assertEqual(last["dialer-proxy"], first["name"])
        self.assertEqual(first["server"], "127.0.0.1")
        with socket.create_connection((first["server"], first["port"]), timeout=3) as sock:
            sock.sendall(TARGET)
            if not panel._header(sock).startswith(b"HTTP/1.1 200 "):
                raise OSError
            sock.sendall(b"x")
            self.assertEqual(sock.recv(1), b"y")
        return dict(ip="1.1.1.1", timezone="Etc/UTC")

    def authorize(self, key):
        response = self.post("clients/nodes", dict(client=key, secret=self.key, port=self.control_port))
        self.assertNotIn(self.key, str(response))
        self.assertEqual([item["label"] for item in response["nodes"]], [NODE])
        self.assertEqual(response, self.post("clients/nodes", dict(client=key)))
        self.assertEqual(panel.client_file(key).stat().st_mode & 0o777, 0o600)
        return dict(env="demo", client=key, node=response["nodes"][0]["value"], mounts=[],
                    landing=dict(type="http", server=IP, port=443, username="fixture", password=self.key))

    def test_create_proof_cannot_be_reused_for_another_intent_or_name(self):
        req = dict(self.authorize("party"), create=True)
        seen = self.post("measure", req)
        seen.pop("meta")
        self.post("prepare", dict(req, env="elsewhere", seen_exit=seen), expected=409)
        self.post("prepare", dict(req, create=False, seen_exit=seen), expected=409)
        del req["create"]
        self.post("prepare", dict(req, seen_exit=seen), expected=409)

    def test_both_clients_measure_preview_run_and_recheck(self):
        self.assertEqual({c["value"] for c in self.post("clients")["clients"]}, set(self.apps))
        for key in self.apps:
            with self.subTest(key=key):
                req = self.authorize(key)
                seen = self.post("measure", req)
                seen.pop("meta")
                plan = self.post("prepare", dict(req, seen_exit=seen))
                self.assertFalse(plan["requires_maintenance"])
                self.assertEqual(plan["host_port"], self.proxy_port)
                self.assertNotIn(self.key, str((plan, seen)))
                self.assertNotIn(IP, str(plan))
                with patch.object(guest, "prepare", return_value={}) as prepare, patch.object(guest, "create"), \
                        patch.object(guest, "network"), patch.object(guest, "apps"), patch.object(guest, "verify_egress"), \
                        patch.object(guest, "verify", return_value=dict(deployed=True, readiness="ready")):
                    self.post("run", dict(ticket=plan["ticket"], maintenance=False), expected=202)
                    self.server.thread.join(5)
                    state = self.post("status", dict(env="demo"))
                    self.assertEqual(state["state"], "complete", state)
                    request = prepare.call_args.args[0]
                ctx = guest._spec(request, self.proxy_port, self.home)
                self.assertEqual(ctx["first_hop_sha256"], request["_first_hop_sha256"])
                env = dict(ASVM_CLIENT=key, LANDING_IP=IP, LANDING_PORT="443", HOST_PROXY_PORT=str(self.proxy_port),
                           FIRST_HOP_SHA256=ctx["first_hop_sha256"])
                with patch.dict(os.environ, env), redirect_stdout(io.StringIO()) as output:
                    panel.client_command("probe")
                    panel.client_command("records")
                    self.assertIn("not_run", output.getvalue())
                    self.assertNotIn(self.key, output.getvalue())
                    self.node_id = str(uuid.uuid4())
                    with self.assertRaises(panel.ClientError):
                        panel.client_command("probe")
                lines = "\n".join(f"{k}={v}" for k,v in env.items()).encode()
                self.assertFalse(guest._tunnel_changed(ctx, lines))
                self.assertTrue(guest._tunnel_changed(dict(ctx, first_hop_sha256="a" * 64), lines))
                self.assertTrue(guest._tunnel_changed(dict(host_port=self.proxy_port), lines))
        self.assertEqual(len(self.received), 10)
        self.assertEqual(set(self.received), {TARGET.splitlines(keepends=True)[0]})

    def test_invalid_routes_and_same_exit_never_authorize_deployment(self):
        body = self.authorize("party")
        for landing in (dict(body["landing"], server="example.org"), dict(body["landing"], server="10.0.0.2"),
                        dict(type="hysteria2", server=IP, port=443, password=self.key)):
            self.post("measure", dict(body, landing=landing), expected=422)
        self.post("measure", dict(body, subscription_file="/invalid"), expected=400)
        self.post("local/measure", body, expected=400)
        self.rules = []
        self.post("measure", body, expected=428)
        for rules in ([RULE, RULE], [dict(RULE, proxy="DIRECT")], [dict(type="Match"), RULE]):
            self.rules = rules
            self.post("measure", body, expected=422)
        self.rules = [RULE]
        self.mode = "global"
        self.post("measure", body, expected=422)
        self.assertFalse(self.received)
        self.mode = "rule"
        self.direct = True
        self.post("measure", body, expected=422)
        self.direct = False
        seen = self.post("measure", body)
        seen.pop("meta")
        self.post("prepare", dict(body, seen_exit=seen, landing=dict(body["landing"], username="new")), expected=409)
        preview = self.post("prepare", dict(body, seen_exit=seen))
        self.node_id = str(uuid.uuid4())
        with patch.object(guest, "prepare") as prepare:
            self.post("run", dict(ticket=preview["ticket"], maintenance=False), expected=202)
            self.server.thread.join(5)
            self.assertEqual(self.post("status", dict(env="demo"))["state"], "action_required")
            prepare.assert_not_called()
        self.apps.clear()
        self.post("measure", body, expected=422)

    def test_unprotected_controller_and_takeover_before_secret(self):
        auth = dict(client="flclash", port=self.control_port, secret=self.key)
        self.anonymous = True
        self.post("clients/nodes", auth, expected=422)
        self.anonymous = False
        self.post("clients/nodes", dict(auth, port=1), expected=422)
        self.post("clients/nodes", dict(auth, server=IP), expected=400)
        self.post("clients/nodes", dict(auth, secret="wrong"), expected=422)
        self.owner.side_effect = [None, None, panel.ClientError("连接归属无法确认")]
        self.assertIn("连接归属", self.post("clients/nodes", auth, expected=422)["error"])
        self.assertEqual(self.authenticated, 1)  # Only the anonymous request to the unprotected fixture.
        self.assertFalse(panel.client_file("flclash").exists())

    def test_damaged_credentials_safe_reauthorization_and_rule_shapes(self):
        req = self.authorize("party")
        path = panel.client_file("party")
        path.write_bytes(b"{")
        self.assertIn("重新授权", self.post("clients/nodes", {"client":"party"}, expected=422)["error"])
        self.assertEqual(self.authorize("party"), req)
        self.rules = [dict(RULE, extra=None)]
        client = network.client_route(req, measure=True)
        good = "香港 / IEPL #1 @ 倍率:1.5x = A"
        names = [good, "a,b", "a\nDIRECT", "https://example.org", "secret=abcd"]
        with patch.object(client, "get", return_value={"proxies":{
            n:dict(name=n, type="Http", id=self.node_id, **{"dialer-proxy":""}) for n in names}}):
            self.assertEqual(list(client.list_nodes().values()), [good])
        path.chmod(0o644)
        self.post("clients/nodes", dict(client="party", secret=self.key, port=self.control_port), expected=422)
        path.unlink()
        target = self.home / "untouched"
        target.write_bytes(b"fixture")
        path.symlink_to(target)
        self.post("clients/nodes", dict(client="party", secret=self.key, port=self.control_port), expected=422)
        self.assertEqual(target.read_bytes(), b"fixture")

    def test_rebind_original_instance_requires_new_measurement_and_consent(self):
        req = dict(self.authorize("flclash"), env="original-vm", rebind=True)
        stale = self.post("measure", req)
        stale.pop("meta")
        self.node_id = str(uuid.uuid4())
        self.post("measure", req, expected=422)
        req.update(node=self.authorize("flclash")["node"])
        self.post("prepare", dict(req, seen_exit=stale), expected=409)
        seen = self.post("measure", req)
        seen.pop("meta")
        self.post("prepare", dict(req, seen_exit=seen), expected=422)  # Original disk missing.
        existing = dict(instance="existing", ports=dict(SSH_LOCAL_PORT=4101, BROWSER_VNC_PORT=4102),
                        requires_maintenance=True)
        with patch.object(guest, "preview", return_value=existing), patch.object(guest, "prepare", return_value={}) as prepare, \
                patch.object(guest, "create"), patch.object(guest, "network"), patch.object(guest, "apps"), \
                patch.object(guest, "verify_egress") as verify, \
                patch.object(guest, "verify", return_value=dict(deployed=True, readiness="ready")):
            plan = self.post("prepare", dict(req, seen_exit=seen))
            self.assertTrue(plan["vm_maintenance"])
            self.post("run", dict(ticket=plan["ticket"], maintenance=False), expected=409)
            self.post("run", dict(ticket=plan["ticket"], maintenance=True), expected=202)
            self.server.thread.join(5)
            result = self.post("status", dict(env=req["env"]))
            self.assertEqual(result["state"], "complete", result)
            self.assertEqual(prepare.call_args.args[0]["env"], req["env"])
            self.assertTrue(prepare.call_args.args[0]["rebind"])
            verify.assert_called_once()

    def test_kernel_socket_table_formats_race_and_ambiguous_ownership(self):
        prefix = "Proto Recv-Q Send-Q Local Address Foreign Address (state) "
        header = prefix + "rxbytes txbytes rhiwat shiwat process:pid state options"
        listen = "tcp4 0 0 127.0.0.1.9090 *.* LISTEN 0 0 25 25 mihomo:42 0 0"
        accepted = "tcp4 0 0 127.0.0.1.9090 127.0.0.1.50101 ESTABLISHED 0 0 25 25 mihomo:42 0 0"
        legacy = [prefix+"rhiwat shiwat pid epid state", listen.replace("0 0 25 25 mihomo:42", "25 25 42"),
                  accepted.replace("0 0 25 25 mihomo:42", "25 25 42")]
        self.assertEqual(panel._socket_owners(legacy, 9090, 50101), ([42], [42]))
        core = self.apps["party"]
        with patch.object(panel, "_executable", return_value=core[1]), patch.object(subprocess, "Popen") as popen:
            proc = popen.return_value.__enter__.return_value
            proc.wait.return_value = 0
            for rows in ([header, listen, accepted.replace(":42", ":41")], [header, listen, listen, accepted],
                         [header, listen.replace("127.0.0.1", "*"), accepted], ["unknown", listen, accepted],
                         [header, listen, accepted, accepted], [header, listen, accepted.replace("50101","50102")],
                         [header, listen, accepted.replace(":42",":42 other:41")]):
                proc.stdout = rows
                with self.assertRaisesRegex(panel.ClientError, "归属"):
                    self.ownership(core, 9090, 50101)
            with patch.object(panel, "_socket_owners", side_effect=[([42], []), ([42], [0]), ([42], [42])]):
                self.ownership(core, 9090, 50101)
            proc.wait.return_value = 1
            proc.stdout = [header, listen, accepted]
            with self.assertRaisesRegex(panel.ClientError, "归属"):
                self.ownership(core, 9090, 50101)

    def test_nettop_requires_empty_success_and_server_side_socket_in_same_sample(self):
        core = self.apps["party"]
        header = b",state,\nCore X.42,,\n"
        listen = b"tcp4 127.0.0.1:9090<->*:*,Listen,\n"
        accepted = b"tcp4 127.0.0.1:9090<->127.0.0.1:50101,Established,\n"
        reverse = b"tcp4 127.0.0.1:50101<->127.0.0.1:9090,Established,\n"
        table = header + listen + accepted
        with patch.object(panel, "_executable", return_value=core[1]) as executable, \
                patch.object(subprocess, "Popen") as popen, patch.object(subprocess, "check_output") as sample:
            proc = popen.return_value.__enter__.return_value
            for code, rows in ((1, []), (0, ["\n"]), (0, ["broken"])):
                proc.wait.return_value, proc.stdout = code, rows
                with self.assertRaises(panel.ClientError):
                    self.ownership(core, 9090, 50101)
            sample.assert_not_called()
            proc.wait.return_value, proc.stdout = 0, []
            sample.return_value = header + listen
            self.ownership(core, 9090)
            self.assertEqual(sample.call_args.args[0][0], "/usr/bin/nettop")
            self.assertEqual(sample.call_args.kwargs["timeout"], 3)
            sample.return_value = table + b"client.71,,\n" + reverse
            self.ownership(core, 9090, 50101)
            for bad in (b"", table[:-1], table + accepted, table + listen, table + b"bad\n",
                        table + listen.replace(b"127.0.0.1", b"*"), table + b"tcp6 ::1.9090<->*.*,Listen,\n",
                        header + listen + reverse, header + listen + b"other.77,,\n" + accepted,
                        header + accepted, table.replace(b"50101", b"50102"), table.replace(b"42", b"0")):
                sample.return_value = bad
                with self.assertRaises(panel.ClientError):
                    self.ownership(core, 9090, 50101)
            sample.side_effect = subprocess.TimeoutExpired("nettop", 3)
            with self.assertRaises(panel.ClientError):
                self.ownership(core, 9090)
            sample.side_effect = None
            sample.return_value = table
            executable.return_value = Path("/tmp/changed")
            with self.assertRaises(panel.ClientError):
                self.ownership(core, 9090, 50101)

    def test_app_and_listener_ownership(self):
        binaries = ["/Applications/Clash Party.app/Contents/MacOS/Clash Party",
                    "/Applications/Clash Party.app/Contents/Resources/sidecar/mihomo",
                    "/Applications/FlClash.app/Contents/MacOS/FlClash",
                    "/Applications/FlClash.app/Contents/MacOS/FlClashCore",
                    "/tmp/FlClashCore"]
        rows = "".join(f"{0 if i in (1, 3) else os.getuid()} {i} {name}\n" for i, name in enumerate(binaries)).encode()
        with patch.object(subprocess, "check_output", return_value=rows), \
                patch.object(panel, "_trusted_executable", return_value=True), \
                patch.object(panel, "_executable", side_effect=lambda pid: Path(binaries[pid])):
            discovered = self.discovery()
            self.assertEqual(discovered["party"][0], 1)
            self.assertEqual(discovered["flclash"][0], 3)
        with patch.object(subprocess, "check_output", return_value=rows), \
                patch.object(panel, "_executable", return_value=Path("/tmp/FlClashCore")), \
                patch.object(panel, "_trusted_executable", return_value=True):
            self.assertEqual(self.discovery(), {})
        if sys.platform == "darwin":
            with socket.create_connection(("127.0.0.1", self.control_port)) as sock:
                own = (os.getpid(), panel._executable(os.getpid()))
                self.ownership(own, self.control_port, sock.getsockname()[1])
                with self.assertRaises(panel.ClientError):
                    self.ownership(own, self.control_port, 1)
            self.apps["party"] = own
            self.owner.side_effect = self.ownership
            self.post("measure", self.authorize("party"))

    def test_private_ssh_target_rejects_other_endpoints_and_stale_connections(self):
        request = self.authorize("party")
        self.rules = [dict(RULE, payload="9.9.9.9/32"), RULE]
        route = network.client_route(request, measure=True)
        binding = route.key, route.ip, route.target, route.binding, route.listener
        with panel.landing_relay(binding, str(self.home / "test.sock")) as relay:
            with socket.socket(socket.AF_UNIX) as sock:
                sock.settimeout(3)
                sock.connect(relay.server_address)
                sock.sendall(TARGET.replace(b":443", b":444"))
                self.assertFalse(sock.recv(1))
                self.assertFalse(self.received)
            with socket.socket(socket.AF_UNIX) as sock:
                sock.settimeout(3)
                sock.connect(relay.server_address)
                sock.sendall(TARGET)
                self.assertIn(b"200", panel._header(sock))
                self.assertEqual(route.connections(), 1)
                with self.assertRaises(panel.ClientError):
                    route.connections(previous={self.active[0]["id"]})
                self.active[0]["metadata"]["inboundPort"] = 1
                with self.assertRaises(panel.ClientError):
                    route.connections()
            self.assertTrue(relay.verified.is_set())

    def test_core_cache_tamper_and_read_only_preview(self):
        cache = self.home / "DevTools/state/asvm-install-assets"
        cache.mkdir(mode=0o700, parents=True)
        assets = guest.assets
        with patch.object(assets.platform, "machine", return_value="arm64"), \
                patch.object(assets.platform, "system", return_value="Darwin"), \
                patch.object(assets, "download") as download:
            with self.assertRaises(assets.GuestError):
                assets.probe_core(self.home)
            download.assert_not_called()
            download.side_effect = assets.GuestError("可继续部署或提供离线包")
            with self.assertRaisesRegex(assets.GuestError, "首次测量需要直连 GitHub"):
                assets.probe_core(self.home, download_allowed=True)
            def corrupt(path, *_args):
                path.write_bytes(b"modified")
            download.side_effect = corrupt
            with self.assertRaisesRegex(assets.GuestError, "SHA-256"):
                assets.probe_core(self.home, download_allowed=True)
            self.assertFalse((self.home / "probe-core").exists())

    def test_vm_start_and_tunnel_fail_before_lima_on_missing_authorization(self):
        self.assertFalse((self.home / ".tunnel-enabled").exists())
        root = Path(__file__).resolve().parents[1]
        for file in ("ctl.sh", "proxy-tunnel.sh", "status-panel.py"):
            (self.home / file).write_bytes((root / "host" / file).read_bytes())
        lima = self.home / "limactl"
        lima.write_text('#!/bin/sh\ntouch "$HOME/lima-called"\nexit 1\n')
        lima.chmod(0o700)
        (self.home / "env.sh").write_text(f"""ASVM_CLIENT=unknown
ENV_NAME=fixture
LIMA_BIN={lima}
LIMA_HOME={self.home}
LIMA_INSTANCE=fixture
SSH_HOST=fixture
GUEST_USER=fixture
GUEST_UID=501
HOST_PROXY_PORT=7777
VM_TUNNEL_PORT=8888
EGRESS_IP={IP}
EGRESS_TZ=Etc/UTC
LANDING_IP={IP}
LANDING_PORT=443
FIRST_HOP_SHA256={'a'*64}
""")
        for script, action in (("ctl.sh", "vm-start"), ("ctl.sh", "tunnel-start"), ("proxy-tunnel.sh", "")):
            if script == "proxy-tunnel.sh":
                (self.home / ".tunnel-enabled").touch()
            result = subprocess.run(["/bin/sh", str(self.home / script), action], timeout=5, capture_output=True)
            self.assertNotEqual(result.returncode, 0)
            self.assertFalse((self.home / "lima-called").exists())
            self.assertFalse((self.home / ".tunnel-enabled").exists())
