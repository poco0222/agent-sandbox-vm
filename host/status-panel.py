#!/usr/bin/env python3
"""Serve the local sandbox diagnostics and lifecycle control panel."""

import argparse
from contextlib import contextmanager
import ctypes
import hashlib
from functools import lru_cache
import http.client
import select
import socket
import socketserver
from datetime import datetime, timezone
import errno
import fcntl
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import ipaddress
from itertools import chain
import json
import os
from pathlib import Path
import re
import secrets
import signal
import stat
import subprocess
import sys
import tempfile
import threading
import time
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError


HOST_FILES = Path(__file__).resolve().parent
HOST_CHECKS = ("vm", "vm_agent", "host_proxy", "tunnel_agent")
GUEST_CHECKS = (
    "tunnel_listener",
    "nftables.service",
    "systemd-networkd.service",
    "mihomo.service",
    "firewall",
    "browser",
)
NEW_GUEST_CHECKS = (
    "guest_tz",
    "guest_locale",
    "dns_isolation",
    "ipv6_isolation",
    "systemd_hardening",
    "claude_env_hygiene",
    "mount_boundary",
    "guest_fonts",
)
CHECK_STATES = {"pass", "fail", "unknown", "stopped", "info"}
EXTRA_CHECK_STATES = CHECK_STATES | {"not_run"}
INVOCATION_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
READY_HOST_CHECKS = ("vm", "vm_agent", "host_proxy", "tunnel_agent", "clash_rules", "clash_connections")
READY_GUEST_CHECKS = GUEST_CHECKS[:-1] + NEW_GUEST_CHECKS[:-1] + ("claude_binary",)
READY_CONFIG = (
    "ENV_NAME", "LIMA_BIN", "LIMA_HOME", "LIMA_INSTANCE", "SSH_HOST",
    "GUEST_USER", "GUEST_UID", "HOST_PROXY_PORT", "VM_TUNNEL_PORT", "EGRESS_IP", "EGRESS_TZ",
)


# The installer and deployed controls import this same standalone implementation.
CLIENTS = {
    "party": ("Clash Party", ("Resources/sidecar/mihomo", "Resources/sidecar/mihomo-alpha",
                               "Resources/sidecar/mihomo-smart")),
    "flclash": ("FlClash", ("MacOS/FlClashCore",)),
}
CLIENT_PORTS = {"party": (9090, 9091), "flclash": (9090,)}
CLIENT_TYPES = {"shadowsocks", "shadowsocksr", "socks5", "http", "vmess", "vless", "trojan",
                "snell", "anytls", "wireguard", "hysteria", "hysteria2", "tuic"}
CLIENT_UUID = re.compile(r"[a-f0-9]{8}-(?:[a-f0-9]{4}-){3}[a-f0-9]{12}")
CLIENT_ERRORS = (OSError, ValueError, KeyError, AttributeError, TypeError, IndexError, OverflowError,
                 RecursionError, http.client.HTTPException, subprocess.SubprocessError)


class ClientError(ValueError):
    pass


class MissingRule(ClientError):
    pass


def _executable(pid):
    buffer = ctypes.create_string_buffer(4096)
    if ctypes.CDLL("/usr/lib/libproc.dylib").proc_pidpath(pid, buffer, len(buffer)) <= 0:
        raise OSError
    return Path(os.fsdecode(buffer.value))


@lru_cache(maxsize=16)
def _signed_binary(path, version):
    # Include filesystem identity in the cache key so an update must pass verification again.
    return subprocess.run(["/usr/bin/codesign", "--verify", "--strict", path], timeout=5,
                          stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL).returncode == 0


def _trusted_executable(path, root):
    if path.resolve(strict=True) != path:
        return False
    for entry in (path, *path.parents):
        if entry == root:
            break
        info = entry.lstat()
        if info.st_uid not in (0, os.getuid()) or info.st_mode & 0o022:
            return False
    binary = path.stat()
    return (stat.S_ISREG(binary.st_mode) and
            _signed_binary(path, (binary.st_dev, binary.st_ino, binary.st_ctime_ns, binary.st_size)))


def running_clients():
    # comm contains the executable, never arguments, profiles or environment.
    raw = subprocess.check_output(["/bin/ps", "-axww", "-o", "uid=,pid=,comm="],
                                  stderr=subprocess.DEVNULL, timeout=3)
    processes = {}
    for line in os.fsdecode(raw).splitlines():
        fields = line.split(None, 2)
        if len(fields) == 3 and fields[0] in ("0", str(os.getuid())) and fields[1].isdigit():
            processes.setdefault(Path(fields[2]), []).append(int(fields[1]))
    found = {}
    for key, (name, binaries) in CLIENTS.items():
        for root in (Path("/Applications"), Path.home().resolve() / "Applications"):
            bundle = root / (name + ".app") / "Contents"
            app = bundle / "MacOS" / name
            if app not in processes:
                continue
            try:
                if not _trusted_executable(app, root) or not any(_executable(p) == app for p in processes[app]):
                    continue
                cores = [(pid, bundle / binary) for binary in binaries for pid in processes.get(bundle / binary, ())
                         if _executable(pid) == bundle / binary and _trusted_executable(bundle / binary, root)]
                found[key] = cores[0] if len(cores) == 1 and key not in found else None
            except (OSError, subprocess.SubprocessError):
                found[key] = None
    return found


def _socket_owners(lines, port, peer):
    local, remote = f"127.0.0.1.{port}", f"127.0.0.1.{peer}"
    listeners, accepted = [], []
    columns = None
    for line in lines:
        if line.startswith("Proto"):
            columns = line.replace("Local Address", "Local").replace("Foreign Address", "Foreign").split()
            if columns[:6] != ["Proto", "Recv-Q", "Send-Q", "Local", "Foreign", "(state)"]:
                raise ValueError
            index = columns.index("process:pid" if "process:pid" in columns else "pid")
            continue
        row = line.split()
        if len(row) < 6 or row[0] not in ("tcp4", "tcp46", "tcp6"):
            continue
        if row[3] == f"*.{port}" and row[5] == "LISTEN":
            raise ValueError
        if row[3] != local:
            continue
        listening = row[5] == "LISTEN" and row[4] == "*.*"
        if not listening and not (peer and row[4] == remote and row[5] == "ESTABLISHED"):
            continue
        # A process name containing spaces must not shift a lookalike PID into the owner column.
        if (not columns or row[0] != "tcp4" or len(row) != len(columns)
                or not all(field.isdecimal() for field in row[6:index])):
            raise ValueError
        owner = row[index]
        if columns[index] == "process:pid":
            owner = owner.split(":", 1)[1]
        if not owner.isdecimal():
            raise ValueError
        (listeners if listening else accepted).append(int(owner))
    return listeners, accepted


def _nettop_owners(table, port, peer):
    # One numeric TCP sample. A socket belongs only to its current process block.
    def endpoint(value, family):
        address, _, number = value.rpartition(':' if family == 'tcp4' else '.')
        if not re.fullmatch('[1-9][0-9]{0,4}', number) or int(number) > 65535:
            raise ValueError
        if address != '*':
            host, zone, scope = address.partition('%')
            if zone and not re.fullmatch('[a-zA-Z0-9_.-]+', scope):
                raise ValueError
            (ipaddress.IPv4Address if family == 'tcp4' else ipaddress.IPv6Address)(host)
        return address, int(number)

    lines = table.split('\n')
    if lines[0] != ',state,' or lines[-1] != '':
        raise ValueError
    pid = None
    listeners, accepted = [], []
    for line in lines[1:-1]:
        fields = line.split(',')
        if len(fields) != 3 or fields[2] or not line.isprintable():
            raise ValueError
        label, state, _ = fields
        if not state:
            name, _, number = label.rpartition('.')
            if (not name.strip() or '<->' in name or name.startswith(('tcp4 ', 'tcp6 ')) or
                    not re.fullmatch('[1-9][0-9]{0,9}', number) or int(number) > 2147483647):
                raise ValueError
            pid = int(number)
            continue
        family, _, pair = label.partition(' ')
        if not pid or family not in ('tcp4', 'tcp6') or pair.count('<->') != 1:
            raise ValueError
        local, remote = pair.split('<->')
        address, number = endpoint(local, family)
        if state != 'Listen':
            if state not in ('Established', 'CloseWait', 'FinWait1', 'FinWait2', 'SynSent', 'SynReceived',
                             'Closing', 'LastAck', 'TimeWait', 'Closed') or endpoint(remote, family)[0] == '*':
                raise ValueError
            if (peer and state == 'Established' and family == 'tcp4' and
                    local == f'127.0.0.1:{port}' and remote == f'127.0.0.1:{peer}'):
                accepted.append(pid)
            continue
        if remote != ('*:*' if family == 'tcp4' else '*.*'):
            raise ValueError
        if number == port:
            if family != 'tcp4' or address != '127.0.0.1':
                raise ValueError
            listeners.append(pid)
    return listeners, accepted


def _check_owner(core, port, peer=None):
    # macOS denies cross-UID fd enumeration for setuid cores. Stream the kernel TCP table instead.
    pid, path = core
    env = {"LC_ALL": "C", "PATH": "/usr/bin:/bin"}
    try:
        for attempt in range(4):
            with subprocess.Popen(["/usr/sbin/netstat", "-anv", "-p", "tcp"], stdout=subprocess.PIPE,
                                  stderr=subprocess.DEVNULL, encoding="ascii", errors="replace",
                                  env=env) as proc:
                timer = threading.Timer(3, proc.kill)
                timer.start()
                try:
                    lines = iter(proc.stdout)
                    first = next(lines, None)
                    if first is not None:
                        listeners, accepted = _socket_owners(chain((first,), lines), port, peer)
                    if proc.wait():
                        break
                finally:
                    timer.cancel()
            if first is None:
                table = subprocess.check_output(["/usr/bin/nettop", "-L", "1", "-m", "tcp", "-n", "-J", "state"],
                                                env=env, stderr=subprocess.DEVNULL, timeout=3)
                listeners, accepted = _nettop_owners(table.decode(), port, peer)
            if listeners != [pid] or _executable(pid) != path:
                break
            if peer is None or accepted == [pid]:
                return
            # The kernel may not have assigned the accepted socket to its process yet.
            if accepted not in ([], [0]) or attempt == 3:
                break
            time.sleep(.04)
    except (OSError, subprocess.SubprocessError, ValueError, IndexError):
        pass
    raise ClientError("无法确认回环监听或连接归属，请核对客户端内核、本机监听和端口占用。")


def client_file(key):
    if key not in CLIENTS:
        raise ValueError
    path = Path.home().resolve() / "DevTools/state/asvm-clients"
    if path.resolve() != path:
        raise OSError
    return path / (key + ".json")


def client_credentials(key, *, validate_only=False):
    path = client_file(key)
    parent = path.parent.stat()
    if parent.st_uid != os.getuid() or parent.st_mode & 0o077:
        raise OSError
    with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb") as src:
        info = os.fstat(src.fileno())
        if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_nlink != 1
                or info.st_mode & 0o077 or info.st_size > 8192):
            raise OSError
        if not validate_only:
            return json.load(src)


def _unique(items):
    result = dict(items)
    if len(result) != len(items):
        raise ValueError
    return result


class Client:
    def __init__(self, key, credentials=None):
        if key not in CLIENTS:
            raise ValueError
        self.key = key
        self.core = running_clients().get(key)
        if not self.core:
            raise ClientError("未确认运行中的客户端内核，请从应用程序目录启动自带内核。")
        try:
            auth = credentials if credentials is not None else client_credentials(key)
            self.port, self.secret = auth["port"], auth["secret"]
        except CLIENT_ERRORS:
            raise ClientError("无法读取本机授权，请启用外部控制器并重新授权。") from None
        if (type(self.port) is not int or self.port not in CLIENT_PORTS[key]
                or not isinstance(self.secret, str) or not re.fullmatch(r"[!-~]{1,1024}", self.secret)):
            raise ClientError("请检查本机控制端口和外部控制器密钥。")
        self.get("/configs", anonymous=True)
        config = self.get("/configs")
        self.listener = config.get("mixed-port") or config.get("port")
        if (config.get("allow-lan") is not False or type(self.listener) is not int
                or not 1 <= self.listener <= 65535 or self.listener == self.port):
            raise ClientError("请关闭允许局域网连接，仅启用本机 mixed 或 HTTP 监听。")
        _check_owner(self.core, self.listener)
        self.mode = config["mode"]
        self.nodes = self.list_nodes()

    def get(self, resource, anonymous=False):
        # Verify the accepted TCP connection before sending a bearer token, even after a port takeover.
        if anonymous:
            _check_owner(self.core, self.port)
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=3)
        try:
            try:
                conn.connect()
            except OSError:
                raise ClientError("无法连接本机控制器，请检查监听设置和端口占用。") from None
            _check_owner(self.core, self.port, conn.sock.getsockname()[1])
            conn.request("GET", resource, headers={} if anonymous else {"Authorization": "Bearer " + self.secret})
            response = conn.getresponse()
            if anonymous:
                if response.status != 401:
                    raise ClientError("请启用外部控制器密钥，拒绝匿名访问后重试。")
                return
            if response.status != 200:
                raise ClientError("客户端拒绝了读取请求，请重新授权。")
            limit = 8 * 1024 * 1024
            data = response.read(limit + 1)
            if len(data) > limit:
                raise ValueError
            return json.loads(data, object_pairs_hook=_unique)
        finally:
            conn.close()

    def list_nodes(self):
        nodes = {}
        for name, proxy in self.get("/proxies")["proxies"].items():
            if (not 0 < len(name) <= 200 or name != name.strip() or not name.isprintable()
                    or re.search(r"[,\\?]|://|:[^\s@]+@|(?i:bearer |password|secret|token|private.key|密钥|密码)", name)
                    or name.upper() in {"DIRECT", "REJECT", "REJECT-DROP", "GLOBAL", "PASS", "MATCH", "COMPATIBLE"}
                    or (len(self.secret) >= 6 and self.secret in name)
                    or proxy.get("name") != name or proxy.get("type", "").lower() not in CLIENT_TYPES
                    or proxy.get("dialer-proxy") != ""
                    or not CLIENT_UUID.fullmatch(proxy.get("id", ""))):
                continue
            # Mihomo generates a fresh UUID on reload. Never silently adopt a same-name replacement.
            token = json.dumps([self.key, self.port, self.listener, name, proxy["id"], proxy["type"]])
            nodes[hashlib.sha256(token.encode()).hexdigest()] = name
        return nodes

    def route(self, ip, port, node):
        address = ipaddress.IPv4Address(ip)
        if not address.is_global or address.is_multicast or type(port) is not int or not 1 <= port <= 65535:
            raise ClientError("请填写落地公网 IPv4 和有效端口。")
        if node not in self.nodes:
            raise ClientError("首跳节点或监听已变化，请刷新节点并重新选择。")
        if self.mode != "rule":
            raise ClientError("请在客户端切换到规则模式并重新检测。")
        self.ip, self.target, self.name, self.node = ip, port, self.nodes[node], node
        self.binding = hashlib.sha256(json.dumps([node, ip, port]).encode()).hexdigest()
        rules = self.get("/rules")["rules"]
        if not isinstance(rules, list):
            raise ValueError
        exact = []
        shadowed = False
        for rule in rules:
            extra = rule.get("extra")
            disabled = False if extra is None else extra.get("disabled", False)
            if type(disabled) is not bool:
                raise ValueError
            if disabled:
                continue
            kind = rule["type"].upper().replace("-", "")
            if kind in ("IPCIDR", "IPCIDR6"):
                if address not in ipaddress.ip_network(rule["payload"], strict=False):
                    continue
                if kind == "IPCIDR" and rule["payload"] == ip + "/32":
                    exact.append(rule["proxy"])
                    continue
            if not exact:
                shadowed = True
        if not exact:
            raise MissingRule("尚未固定此落地的首跳。")
        if shadowed or exact != [self.name]:
            raise ClientError("请核对已有精确规则及其他 VM 的使用情况，将唯一匹配所选节点的规则置顶后重载。")
        return self

    def _rows(self):
        rows = self.get("/connections")["connections"]
        if rows is None:  # Mihomo serializes its empty connection slice as null.
            rows = []
        if not isinstance(rows, list):
            raise ValueError
        for row in rows:
            if (not CLIENT_UUID.fullmatch(row["id"]) or not isinstance(row["metadata"], dict)
                    or not {"host", "destinationIP"}.intersection(row["metadata"]) or "destinationPort" not in row["metadata"]):
                raise ValueError
        return rows

    def connections(self, source=None, previous=()):
        count = 0
        for row in self._rows():
            meta = row["metadata"]
            if source is not None and str(meta.get("sourcePort")) != str(source):
                continue
            if (meta.get("destinationIP") or meta.get("host")) != self.ip or str(meta.get("destinationPort")) != str(self.target):
                continue
            if (row["id"] in previous or meta.get("sourceIP") != "127.0.0.1" or meta.get("inboundIP") != "127.0.0.1"
                    or str(meta.get("inboundPort")) != str(self.listener)
                    or meta.get("network") != "tcp" or meta.get("type") != "HTTPS"
                    or row["chains"] != [self.name] or row["rule"].upper().replace("-", "") != "IPCIDR"
                    or row.get("rulePayload") != self.ip + "/32"):
                raise ClientError("活动连接与指定首跳不符，已拒绝使用。")
            count += 1
        return count

    @contextmanager
    def connect(self):
        with socket.create_connection(("127.0.0.1", self.listener), timeout=5) as sock:
            source = sock.getsockname()[1]
            _check_owner(self.core, self.listener, source)
            previous = {row["id"] for row in self._rows()}
            authority = f"{self.ip}:{self.target}"
            sock.sendall(f"CONNECT {authority} HTTP/1.1\r\nHost: {authority}\r\n\r\n".encode())
            if not re.match(rb"HTTP/1\.[01] 200 ", _header(sock)):
                raise ClientError("客户端未接受落地连接，请检查 HTTP 监听。")
            deadline = time.monotonic() + 6
            while time.monotonic() < deadline:
                count = self.connections(source, previous)
                if count:
                    if count != 1 or self.list_nodes().get(self.node) != self.name:
                        raise ClientError("首跳证据已变化，请重新检测。")
                    yield sock
                    return
                time.sleep(.1)
            raise ClientError("未观察到本次连接经过指定首跳，请检查落地端口和节点。")


def _header(sock):
    data = bytearray()
    while len(data) < 8192:
        byte = sock.recv(1)
        if not byte:
            break
        data.extend(byte)
        if data.endswith(b"\r\n\r\n"):
            return bytes(data)
    raise ValueError


def bound_client(key, ip, port, binding, listener):
    client = Client(key)
    matches = [node for node in client.nodes if hashlib.sha256(json.dumps([node, ip, port]).encode()).hexdigest() == binding]
    if client.listener != listener or len(matches) != 1:
        raise ClientError("客户端、节点或监听已变化，请重新选择节点并确认维护。")
    return client.route(ip, port, matches[0])


class LandingRelay(socketserver.BaseRequestHandler):
    def handle(self):
        try:
            self.request.settimeout(10)
            ip, port = self.server.binding[1:3]
            if _header(self.request).split(b"\r\n", 1)[0] not in (
                    f"CONNECT {ip}:{port} HTTP/1.1".encode(), f"CONNECT {ip}:{port} HTTP/1.0".encode()):
                return
            # Do not forward any guest data or landing credentials until this very connection is attested.
            with bound_client(*self.server.binding).connect() as remote:
                self.request.sendall(b"HTTP/1.1 200 Connection established\r\n\r\n")
                self.request.settimeout(None)
                remote.settimeout(None)
                self.server.verified.set()
                while True:
                    for src in select.select([self.request, remote], [], [])[0]:
                        chunk = src.recv(65536)
                        if not chunk:
                            return
                        (remote if src is self.request else self.request).sendall(chunk)
        except CLIENT_ERRORS:
            return


@contextmanager
def landing_relay(binding, path=None):
    server_class = socketserver.ThreadingUnixStreamServer if path else socketserver.ThreadingTCPServer
    with server_class(path or ("127.0.0.1", 0), LandingRelay) as server:
        server.daemon_threads = True
        server.binding = binding
        server.verified = threading.Event()
        thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": .1}, daemon=True)
        thread.start()
        try:
            yield server
        finally:
            server.shutdown()
            thread.join()


def client_command(action):
    env = os.environ
    binding = (env["ASVM_CLIENT"], env["LANDING_IP"], int(env["LANDING_PORT"]),
               env["FIRST_HOP_SHA256"], int(env["HOST_PROXY_PORT"]))
    client = bound_client(*binding)
    if action in ("status", "records"):
        count = client.connections()
        if action == "records":
            print("clash\t" + json.dumps({
                "clash_rules": {"status": "pass", "value": "matched", "mode": "rule", "fingerprint": client.binding},
                "clash_connections": {"status": "pass" if count else "not_run", "value": count,
                                      "fingerprint": client.binding if count else None}}))
        else:
            print(f"{CLIENTS[client.key][0]} 首跳规则通过，匹配活动连接 {count} 条。")
        return
    with client.connect():
        pass
    if action == "tunnel":
        # OpenSSH connects to a private Unix socket, never directly to a reusable TCP port.
        with tempfile.TemporaryDirectory(dir="/private/tmp", prefix="asvm-") as work:
            path = work + "/landing.sock"
            with landing_relay(binding, path):
                command = ["/usr/bin/ssh", "-F", f'{env["LIMA_HOME"]}/{env["LIMA_INSTANCE"]}/ssh.config',
                           "-N", "-S", "none", "-o", "ControlMaster=no", "-o", "ExitOnForwardFailure=yes",
                           "-o", "ServerAliveInterval=15", "-o", "ServerAliveCountMax=2", "-o", "BatchMode=yes",
                           "-R", f'127.0.0.1:{env["VM_TUNNEL_PORT"]}:{path}', env["SSH_HOST"]]
                with subprocess.Popen(command) as ssh:
                    signal.signal(signal.SIGTERM, lambda *_: ssh.terminate())
                    while True:
                        try:
                            sys.exit(ssh.wait(timeout=5))
                        except subprocess.TimeoutExpired:
                            try:
                                bound_client(*binding).connections()
                            except CLIENT_ERRORS:
                                ssh.terminate()
                                raise


def now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _strip_yaml_comment(line):
    in_sq = False
    in_dq = False
    escaped = False
    out = []
    for idx, ch in enumerate(line):
        if in_dq:
            out.append(ch)
            if escaped:
                escaped = False
            elif ch == "\\":
                escaped = True
            elif ch == '"':
                in_dq = False
        elif in_sq:
            out.append(ch)
            if ch == "'":
                in_sq = False
        else:
            if ch == "#" and (idx == 0 or line[idx - 1] in (" ", "\t")):
                break
            if ch == "'":
                in_sq = True
            elif ch == '"':
                in_dq = True
            out.append(ch)
    return "".join(out)


def _has_unsupported_yaml_outside_quotes(raw_val, forbid_containers=False):
    forbidden = set("&*!|>")
    if forbid_containers:
        forbidden.update("{}[]")
    in_sq = in_dq = escaped = False
    for ch in raw_val:
        if in_dq:
            if escaped:
                escaped = False
            elif ch == "\\":
                escaped = True
            elif ch == '"':
                in_dq = False
        elif in_sq:
            if ch == "'":
                in_sq = False
        else:
            if ch == "'":
                in_sq = True
            elif ch == '"':
                in_dq = True
            elif ch in forbidden:
                return True
    return in_sq or in_dq


def _has_unsupported_yaml_value(raw_val):
    return _has_unsupported_yaml_outside_quotes(raw_val, forbid_containers=False)


def _unquote_yaml_scalar(val):
    s = val.strip()
    if len(s) >= 2 and s[0] == "'" and s[-1] == "'":
        return s[1:-1].replace("''", "'")
    if len(s) >= 2 and s[0] == '"' and s[-1] == '"':
        inner = s[1:-1]
        return re.sub(r'\\(.)', r'\1', inner)
    return s


def _parse_yaml_bool(val):
    s = _unquote_yaml_scalar(val).strip().lower()
    if s in ("true", "yes"):
        return True
    if s in ("false", "no"):
        return False
    return None


def _split_top_colon(text):
    in_sq = False
    in_dq = False
    escaped = False
    for idx, ch in enumerate(text):
        if in_dq:
            if escaped:
                escaped = False
            elif ch == "\\":
                escaped = True
            elif ch == '"':
                in_dq = False
        elif in_sq:
            if ch == "'":
                in_sq = False
        else:
            if ch == "'":
                in_sq = True
            elif ch == '"':
                in_dq = True
            elif ch == ":" and (idx + 1 == len(text) or text[idx + 1] in (" ", "\t")):
                return text[:idx].strip(), text[idx + 1 :].strip()
    return None, None


def _parse_flow_mapping(text):
    s = text.strip()
    if not (s.startswith("{") and s.endswith("}")):
        return None
    inner = s[1:-1].strip()
    if not inner:
        return {}
    if _has_unsupported_yaml_outside_quotes(inner, forbid_containers=True):
        return None
    items = []
    cur = []
    in_sq = in_dq = escaped = False
    for ch in inner:
        if in_dq:
            cur.append(ch)
            if escaped:
                escaped = False
            elif ch == "\\":
                escaped = True
            elif ch == '"':
                in_dq = False
        elif in_sq:
            cur.append(ch)
            if ch == "'":
                in_sq = False
        else:
            if ch == "'":
                in_sq = True
                cur.append(ch)
            elif ch == '"':
                in_dq = True
                cur.append(ch)
            elif ch == ",":
                items.append("".join(cur))
                cur = []
            else:
                cur.append(ch)
    items.append("".join(cur))
    entry = {}
    for pair in items:
        if not pair.strip():
            return None
        k, v = _split_top_colon(pair)
        if (
            k is None
            or _has_unsupported_yaml_outside_quotes(k, forbid_containers=True)
            or _has_unsupported_yaml_outside_quotes(v, forbid_containers=True)
        ):
            return None
        key_name = _unquote_yaml_scalar(k)
        if key_name == "<<":
            return None
        entry[key_name] = v
    return entry


def _finalize_lima_mount(entry):
    if not isinstance(entry, dict) or not entry:
        return None
    raw_mp = entry.get("mountPoint") or entry.get("location") or ""
    if not isinstance(raw_mp, str) or not raw_mp.strip():
        return None
    mp = os.path.expanduser(raw_mp.strip())
    mp = mp.rstrip("/") or "/"
    raw_w = entry.get("writable")
    if raw_w is None:
        writable = False
    elif isinstance(raw_w, bool):
        writable = raw_w
    else:
        parsed_w = _parse_yaml_bool(str(raw_w))
        if parsed_w is None:
            return None
        writable = parsed_w
    return {"mountpoint": mp, "writable": writable}


def parse_lima_mounts(yaml_path):
    """Parse Lima `mounts:` entries from lima.yaml using stdlib only. Returns None if missing/unparseable."""
    try:
        text = Path(yaml_path).read_text(encoding="utf-8")
    except OSError:
        return None
    if not text.strip():
        return None

    lines = text.splitlines()
    mounts_idx = None
    mounts_inline = ""
    for idx, raw in enumerate(lines):
        cleaned = _strip_yaml_comment(raw).rstrip()
        if not cleaned.strip():
            continue
        indent = len(cleaned) - len(cleaned.lstrip(" "))
        if indent == 0:
            key, val = _split_top_colon(cleaned)
            if key is not None and _unquote_yaml_scalar(key) == "mounts":
                mounts_idx = idx
                mounts_inline = val
                break

    if mounts_idx is None:
        return None

    if mounts_inline:
        if mounts_inline in ("[]", "null", "~"):
            return []
        if mounts_inline.startswith("[") and mounts_inline.endswith("]"):
            inner = mounts_inline[1:-1].strip()
            if not inner:
                return []
            if _has_unsupported_yaml_outside_quotes(inner, forbid_containers=False):
                return None
            # Strictly split top-level comma-separated elements; every element must be a flat {...} mapping.
            elements = []
            cur = []
            depth = 0
            in_sq = in_dq = escaped = False
            for ch in inner:
                if in_dq:
                    cur.append(ch)
                    if escaped:
                        escaped = False
                    elif ch == "\\":
                        escaped = True
                    elif ch == '"':
                        in_dq = False
                elif in_sq:
                    cur.append(ch)
                    if ch == "'":
                        in_sq = False
                else:
                    if ch == "'":
                        in_sq = True
                        cur.append(ch)
                    elif ch == '"':
                        in_dq = True
                        cur.append(ch)
                    elif ch in ("[", "]"):
                        return None
                    elif ch == "{":
                        depth += 1
                        if depth > 1:
                            return None
                        cur.append(ch)
                    elif ch == "}":
                        depth -= 1
                        if depth < 0:
                            return None
                        cur.append(ch)
                    elif ch == "," and depth == 0:
                        elements.append("".join(cur).strip())
                        cur = []
                    else:
                        cur.append(ch)
            if in_sq or in_dq or depth != 0:
                return None
            elements.append("".join(cur).strip())
            entries = []
            for elem in elements:
                if not elem or not (elem.startswith("{") and elem.endswith("}")):
                    return None
                parsed = _parse_flow_mapping(elem)
                if parsed is None:
                    return None
                fin = _finalize_lima_mount({
                    k: _unquote_yaml_scalar(v) for k, v in parsed.items()
                })
                if fin is None:
                    return None
                entries.append(fin)
            return entries
        return None

    raw_entries = []
    cur_entry = None
    item_indent = None
    item_key_indent = None
    for raw in lines[mounts_idx + 1 :]:
        cleaned = _strip_yaml_comment(raw).rstrip()
        if not cleaned.strip():
            continue
        indent = len(cleaned) - len(cleaned.lstrip(" "))
        stripped = cleaned.lstrip(" ")
        if indent == 0 and not stripped.startswith("-"):
            break
        if _has_unsupported_yaml_outside_quotes(stripped, forbid_containers=False):
            return None
        if stripped.startswith("-") and (len(stripped) == 1 or stripped[1] in (" ", "\t")):
            if item_indent is not None and indent > item_indent:
                continue
            item_indent = indent
            item_key_indent = None
            if cur_entry is not None:
                raw_entries.append(cur_entry)
            rest = stripped[1:].strip()
            if rest.startswith("["):
                return None
            if rest.startswith("{"):
                parsed = _parse_flow_mapping(rest)
                if parsed is None:
                    return None
                cur_entry = {k: _unquote_yaml_scalar(v) for k, v in parsed.items()}
                continue
            cur_entry = {}
            if rest:
                item_key_indent = len(cleaned) - len(rest)
                k, v = _split_top_colon(rest)
                if (
                    k is None
                    or _has_unsupported_yaml_outside_quotes(k)
                    or _has_unsupported_yaml_outside_quotes(v)
                ):
                    return None
                key_name = _unquote_yaml_scalar(k)
                if key_name == "<<":
                    return None
                cur_entry[key_name] = _unquote_yaml_scalar(v)
        else:
            if cur_entry is None or indent <= (item_indent if item_indent is not None else -1):
                return None
            if item_key_indent is None:
                item_key_indent = indent
            elif indent > item_key_indent:
                continue
            if stripped.startswith("{") or stripped.startswith("["):
                return None
            k, v = _split_top_colon(stripped)
            if (
                k is None
                or _has_unsupported_yaml_outside_quotes(k)
                or _has_unsupported_yaml_outside_quotes(v)
            ):
                return None
            key_name = _unquote_yaml_scalar(k)
            if key_name == "<<":
                return None
            cur_entry[key_name] = _unquote_yaml_scalar(v)

    if cur_entry is not None:
        raw_entries.append(cur_entry)

    mounts = []
    for item in raw_entries:
        fin = _finalize_lima_mount(item)
        if fin is None:
            return None
        mounts.append(fin)
    return mounts


def _safe_mount_label(path):
    cleaned = "".join(ch for ch in str(path) if ch.isprintable()).strip()
    return cleaned[:120]


def evaluate_mount_boundary(guest_info, lima_mounts):
    if not isinstance(guest_info, dict) or not guest_info.get("readable") or lima_mounts is None:
        return {
            "status": "unknown",
            "value": "unavailable",
            "configured_count": len(lima_mounts) if isinstance(lima_mounts, list) else None,
            "mounted_count": None,
            "unexpected_rw": [],
            "missing": [],
            "extra": [],
        }

    configured = {}
    for entry in lima_mounts:
        if not isinstance(entry, dict) or not isinstance(entry.get("mountpoint"), str):
            continue
        mp = entry["mountpoint"].rstrip("/") or "/"
        configured[mp] = configured.get(mp, False) or bool(entry.get("writable", False))

    mounted = {}
    for entry in guest_info.get("mounts", []):
        if not isinstance(entry, dict) or not isinstance(entry.get("mountpoint"), str):
            continue
        mp = entry["mountpoint"].rstrip("/") or "/"
        mounted[mp] = mounted.get(mp, False) or bool(entry.get("rw", False))

    unexpected_rw = [_safe_mount_label(mp) for mp in sorted(mounted) if mounted[mp] and not configured.get(mp, False)]
    missing = [_safe_mount_label(mp) for mp in sorted(configured) if mp not in mounted]
    extra = [_safe_mount_label(mp) for mp in sorted(mounted) if mp not in configured]

    if unexpected_rw:
        status, value = "fail", "unexpected_rw"
    elif extra:
        status, value = "fail", "extra_mount"
    elif missing:
        status, value = "fail", "missing_mount"
    elif not configured and not mounted:
        status, value = "pass", "no_mounts"
    else:
        status, value = "pass", "matched"

    return {
        "status": status,
        "value": value,
        "configured_count": len(configured),
        "mounted_count": len(mounted),
        "unexpected_rw": unexpected_rw[:16],
        "missing": missing[:16],
        "extra": extra[:16],
    }


def parse_check_records(records, *, lima_yaml=None, ready=False):
    checks = {}
    guest_mounts_info = None
    lima_mounts_override = None

    for line in records:
        columns = line.rstrip("\n").split("\t")
        if len(columns) == 5 and columns[0] == "check":
            _, name, status, value, detail = columns
            if name in HOST_CHECKS + GUEST_CHECKS and status in CHECK_STATES:
                check = {"status": status, "value": value[:160]}
                if name in ("vm_agent", "tunnel_agent") and detail.isascii() and detail.isdecimal():
                    check["pid"] = int(detail)
                elif name == "browser" and INVOCATION_ID_RE.fullmatch(detail):
                    check["invocation_id"] = detail
                checks[name] = check
        elif len(columns) == 2 and columns[0] == "clash":
            result = json.loads(columns[1])
            for name in ("clash_rules", "clash_connections"):
                if name in result:
                    checks[name] = result[name]
        elif len(columns) == 3 and columns[0] in ("extra", "jsoncheck"):
            _, name, raw_json = columns
            try:
                obj = json.loads(raw_json)
            except ValueError:
                continue
            extra_checks = NEW_GUEST_CHECKS[:-2] if ready else NEW_GUEST_CHECKS
            if name == "claude_binary" and isinstance(obj, dict) and obj.get("status") in ("pass", "fail", "unknown"):
                checks[name] = {"status": obj["status"]}
            elif name in extra_checks and isinstance(obj, dict) and obj.get("status") in EXTRA_CHECK_STATES:
                checks[name] = obj
            elif name == "guest_mounts" and isinstance(obj, dict):
                guest_mounts_info = obj
            elif name == "lima_mounts" and isinstance(obj, list):
                lima_mounts_override = obj

    if ("mount_boundary" not in checks and checks.get("vm", {}).get("status") != "stopped"
            and guest_mounts_info is not None):
        if ready:
            mounts = guest_mounts_info.get("mounts")
            if (guest_mounts_info.get("readable") is not True or not isinstance(mounts, list)
                    or not all(isinstance(m, dict) and isinstance(m.get("mountpoint"), str)
                               and type(m.get("rw")) is bool for m in mounts)):
                guest_mounts_info = None
            lima_mounts = parse_lima_mounts(lima_yaml) if lima_yaml else None
        elif lima_mounts_override is not None:
            lima_mounts = lima_mounts_override
        else:
            yaml_env = os.environ.get("SANDBOX_LIMA_YAML", "").strip()
            lima_mounts = parse_lima_mounts(yaml_env) if yaml_env else None
        checks["mount_boundary"] = evaluate_mount_boundary(guest_mounts_info, lima_mounts)

    return checks


def pack_status(environment):
    checks = parse_check_records(sys.stdin)
    for name in HOST_CHECKS + ("clash_rules", "clash_connections"):
        checks.setdefault(name, {"status": "unknown"})
    stopped = checks["vm"]["status"] == "stopped"
    if stopped:
        for name in ("vm_agent", "tunnel_agent"):
            if checks[name].get("value") in ("unloaded", "not running"):
                checks[name]["status"] = "info"

    for name in GUEST_CHECKS + NEW_GUEST_CHECKS + ("claude_binary",):
        checks.setdefault(name, {"status": "not_run" if stopped else "unknown"})

    checks["firewall"].setdefault("note", "rules_only_no_fault_drill")
    return {"environment": environment, "checked_at": now(), "checks": checks}


def _public_operation(op):
    if op is None:
        return None
    snap = {
        "id": op["id"],
        "action": op["action"],
        "state": op["state"],
        "started_at": op["started_at"],
        "finished_at": op["finished_at"],
        "elapsed_sec": op["elapsed_sec"],
        "exit_code": op["exit_code"],
        "error": op["error"],
    }
    if op["state"] == "running":
        snap["elapsed_sec"] = round(max(0.0, time.monotonic() - op["_started_mono"]), 2)
    return snap


def _map_op_error(action, exit_code, stderr, timed_out):
    if timed_out:
        return "start_timeout" if action == "vm_start" else "stop_failed"
    if exit_code == 75:
        return "operation_in_progress"
    if action == "vm_start":
        low = (stderr or "").lower()
        if "reverse tunnel" in low:
            return "tunnel_timeout"
        if "timed out" in low or "ssh to become ready" in low:
            return "start_timeout"
        return "start_failed"
    return "stop_failed"


def _safe_stderr(msg):
    try:
        sys.stderr.write(msg + "\n")
        sys.stderr.flush()
    except OSError:
        try:
            sys.stderr = open(os.devnull, "w")
        except OSError:
            sys.stderr = None


def read_epoch(fd, *, strict=False):
    raw = os.read(fd, 64).decode("ascii", errors="strict" if strict else "ignore").strip()
    if raw.isdecimal():
        return int(raw)
    if strict and raw:
        raise ValueError("invalid lifecycle epoch")
    return 0


def read_lifecycle_epoch(lock_path):
    """Read persisted monotonic lifecycle epoch without acquiring LOCK_EX."""
    fd = None
    try:
        fd = os.open(lock_path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
        return read_epoch(fd)
    except OSError:
        return 0
    finally:
        if fd is not None:
            try:
                os.close(fd)
            except OSError:
                pass


def bump_lifecycle_epoch(lock_fd, floor=0):
    """Increment persisted monotonic lifecycle epoch while holding LOCK_EX on lock_fd."""
    os.lseek(lock_fd, 0, os.SEEK_SET)
    nxt = max(read_epoch(lock_fd), floor) + 1
    os.lseek(lock_fd, 0, os.SEEK_SET)
    os.write(lock_fd, f"{nxt}\n".encode("ascii"))
    os.ftruncate(lock_fd, os.lseek(lock_fd, 0, os.SEEK_CUR))
    return nxt


def readiness_epoch(lock_path):
    try:
        fd = os.open(lock_path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except FileNotFoundError:
        return None
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode):
            raise ValueError("invalid lifecycle lock")
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        return info.st_dev, info.st_ino, read_epoch(fd, strict=True)
    finally:
        os.close(fd)


def run_readiness_collector(command, timeout, env=None):
    with subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                          stdin=subprocess.DEVNULL, env=env, start_new_session=True) as proc:
        try:
            stdout, _ = proc.communicate(timeout=timeout)
        except subprocess.TimeoutExpired:
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            proc.communicate()
            raise
    return proc.returncode, stdout.decode("utf-8", errors="replace")


def collect_readiness(state_dir, checks, egress):
    ctl = [str(HOST_FILES / "ctl.sh"), "--ready-collect"]
    lock_path = state_dir / ".vm-lifecycle.lock"
    if not (state_dir / "env.sh").is_file():
        return ["config_missing"]
    rc, raw = run_readiness_collector([*ctl, "config"], timeout=5)
    values = raw.split("\0")
    if rc or len(values) != len(READY_CONFIG) + 1 or values[-1] or not all(values[:-1]):
        return ["config_invalid"]
    config = dict(zip(READY_CONFIG, values[:-1]))
    for key in ("LIMA_INSTANCE", "SSH_HOST", "GUEST_USER"):
        if not re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_.-]*", config[key]):
            return ["config_invalid"]
    for key, limit in (("HOST_PROXY_PORT", 65535), ("VM_TUNNEL_PORT", 65535), ("GUEST_UID", 2**32 - 2)):
        if not re.fullmatch(r"[0-9]{1,10}", config[key]) or not 0 < int(config[key]) <= limit:
            return ["config_invalid"]
    try:
        ipaddress.ip_address(config["EGRESS_IP"])
        if not re.fullmatch(r"[A-Za-z0-9_+/-]{1,100}", config["EGRESS_TZ"]):
            return ["config_invalid"]
        ZoneInfo(config["EGRESS_TZ"])
    except (ValueError, ZoneInfoNotFoundError):
        return ["config_invalid"]
    env = {**os.environ, **config}
    lima_yaml = Path(config["LIMA_HOME"]) / config["LIMA_INSTANCE"] / "lima.yaml"
    try:
        epoch = readiness_epoch(lock_path)
    except BlockingIOError:
        return ["lifecycle_busy"]
    except (OSError, ValueError):
        return ["lifecycle_unavailable"]

    def lifecycle_changed():
        try:
            return readiness_epoch(lock_path) != epoch
        except (OSError, ValueError):
            return True

    for stage, names, timeout in (("host", READY_HOST_CHECKS, 25), ("guest", READY_GUEST_CHECKS, 45)):
        rc, raw = run_readiness_collector([*ctl, stage], timeout=timeout, env=env)
        records = parse_check_records(raw.splitlines(), lima_yaml=lima_yaml, ready=True)
        blockers = []
        for name in names:
            record = records.get(name, {})
            status = record.get("status")
            idle_clash = (name == "clash_connections" and status == "not_run"
                          and type(record.get("value")) is int and record["value"] == 0)
            if status == "pass" or idle_clash:
                checks[name] = status
            elif name == "vm" and status == "stopped":
                checks[name] = "stopped"
                blockers.append("vm_stopped")
            else:
                checks[name] = "fail" if status == "fail" else "unknown"
                blockers.append("claude_binary_missing" if name == "claude_binary" and status == "fail"
                                else f"{name}_{checks[name]}")
            if stage == "host" and blockers:
                break  # The host collector stops at the first rejected prerequisite.
        if lifecycle_changed():
            blockers.append("lifecycle_stale")
        if blockers:
            return blockers
        if rc:
            return ["collector_failed"]

    egress.update(checked=True, expected_matched=False, status="unknown", reason="egress_failed")
    try:
        rc, raw = run_readiness_collector(
            [str(HOST_FILES / "open-claude-browser.sh"), "--egress-sample-json"], timeout=22, env=env,
        )
        status = json.loads(raw)["status"] if rc == 0 else "unknown"
        if status == "pass":
            egress.update(expected_matched=True, status="pass", reason="matched")
        elif status == "fail":
            egress.update(status="fail", reason="egress_mismatch")
    except (OSError, subprocess.TimeoutExpired, ValueError, KeyError, TypeError):
        pass
    blockers = [] if egress["expected_matched"] else [egress["reason"]]
    if lifecycle_changed():
        blockers.append("lifecycle_stale")
    return blockers


def report_readiness(state_dir, as_json):
    checks = dict.fromkeys(READY_HOST_CHECKS + READY_GUEST_CHECKS, "skipped")
    egress = {"checked": False, "expected_matched": None, "status": "skipped", "reason": "preflight_blocked"}
    try:
        blockers = collect_readiness(state_dir, checks, egress)
    except subprocess.TimeoutExpired:
        blockers = ["collector_timeout"]
    except Exception:
        blockers = ["collector_failed"]
    result = {
        "schema_version": 1,
        "checked_at": now(),
        "ready": not blockers,
        "blockers": sorted(blockers),
        "egress": egress,
        "checks": checks,
        "unverified": ["claude_auth", "claude_quota_or_rate_limit", "firewall_fault_drill"],
    }
    if as_json:
        print(json.dumps(result))
    else:
        print(f"ready: {'yes' if result['ready'] else 'no'}")
        print(f"egress: {egress['status']} ({egress['reason']})")
        if blockers:
            print("blockers: " + ", ".join(result["blockers"]))
    return int(bool(blockers))


def render_page(nonce, mode):
    return (
        (HOST_FILES / "status-panel.html").read_bytes()
        .replace(b"__PANEL_NONCE__", nonce.encode())
        .replace(b"__PANEL_MODE__", mode.encode())
    )


def content_security_policy(nonce):
    return (
        "default-src 'none'; "
        f"script-src 'nonce-{nonce}'; style-src 'nonce-{nonce}'; "
        "img-src data:; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'"
    )


def firefox_webrtc(audit, online):
    """Use the same redacted interpretation for the standalone panel and VM acceptance."""
    attempts = audit.get("webrtc_attempts")
    def result(state, title, detail):
        if online and isinstance(attempts, list) and len(attempts) == 2:
            detail = "首轮 UDP 计数受干扰，已独立补测一次。" + detail
        return {"state": state, "title": title, "detail": detail}

    unknown = result("unknown", "无法确认", "采样失败、数据不完整或来自旧版，请重新检测。")
    if (audit.get("status") != "ok" or audit.get("stale")
            or audit.get("mode") != ("stun" if online else "local")):
        return unknown
    rtc = audit.get("webrtc_state")
    scope = audit.get("webrtc_scope")
    udp = audit.get("udp_evidence")
    scopes = {"private_ip": "内网 IP", "public_ip": "公网 IP", "both": "内网及公网 IP"}
    if (rtc in ("ip_exposed", "ip_exposed_incomplete", "stun_timeout_with_local_ip",
                "stun_error_with_local_ip", "local_only_ip")
            or scope in ("private_ip", "public_ip", "both", "unspecified")):
        name = scopes.get(scope, "IP") if isinstance(scope, str) else "IP"
        return result("fail", "发现 IP 暴露" if online else "本地发现 IP",
                      ("发现" if online else "未测公网 STUN。本地发现") + name +
                      " 候选。可能来自代理，不能据此认定为宿主机地址。")
    if not online:
        return result("untested", "未测公网 STUN", "仅检查浏览器配置，未验证联网隔离。")
    signals = audit.get("signals")
    if scope != "none" or not isinstance(signals, list):
        return unknown
    signal = [s for s in signals if isinstance(s, dict) and s.get("id") == "webrtcLeak"]
    if len(signal) != 1:
        return unknown
    if signal[0].get("status") == "hit":
        return result("fail", "发现 IP 暴露", "检测到 IP 候选，来源无法确认。")
    if udp == "drift" or rtc == "isolation_changed":
        return result("unknown", "无法确认", "客机隔离规则、接口或计数异常，请核对后重测。")
    if udp not in ("stun_retry_pattern", "inconclusive", "unavailable"):
        return unknown
    if rtc == "isolated" and udp == "stun_retry_pattern" and signal[0].get("status") == "unknown":
        return result("pass", "本次隔离生效",
                      "ICE 超时，未见 IP。客机规则一致，采样前未见同型小包，采样期间 tun0 的 UDP 丢弃计数符合 48 字节小包成对重传的节奏。计数由客机共享，无法归属到具体数据包。")
    if rtc in ("complete_no_ip", "complete_mdns_only") and signal[0].get("status") == "clear":
        seen = "仅见 mDNS 名称" if rtc == "complete_mdns_only" else "零候选"
        return result("observed", "完成，未见 IP 暴露", f"ICE 采集完成，{seen}。无法据此确认 STUN 可达或 UDP 已阻断。")
    reasons = {
        "stun_timeout_no_ip": "ICE 超时，未见 IP。未取得足够的本轮 UDP 阻断证据。",
        "api_unavailable": "Firefox 无法使用 WebRTC 接口。",
        "probe_error": "STUN 探测出错或候选格式异常。",
        "error": "WebRTC 初始化、协商或采样失败。",
        "setup_failed": "ICE 未进入有效采集状态。",
    }
    return result("unknown", "无法确认", reasons[rtc]) if isinstance(rtc, str) and rtc in reasons else unknown


def auto_egress_allowed(payload):
    checks = payload.get("checks")
    required = ("vm", "vm_agent", "host_proxy", "tunnel_agent", "tunnel_listener", "firewall",
                "nftables.service", "systemd-networkd.service", "mihomo.service", "clash_rules",
                "dns_isolation", "ipv6_isolation", "guest_tz")
    if not isinstance(checks, dict) or not all(
            isinstance(checks.get(k), dict) and checks[k].get("status") == "pass" for k in required):
        return False
    live = checks.get("clash_connections")
    return (isinstance(live, dict) and (live.get("status") == "pass" or
            (live.get("status") == "not_run" and type(live.get("value")) is int and live["value"] == 0)))


def create_panel(state_dir, *, writable, host_files=HOST_FILES, observe=None, environment=None):
    """One instance's collectors, lifecycle supervisor and locks, independent of HTTP."""
    mode = "control" if writable else "readonly"
    env = {**os.environ, "SANDBOX_DIAGNOSTIC_STATE_DIR": str(state_dir)}
    lock_path = state_dir / ".vm-lifecycle.lock"
    manual_egress = state_dir / ".dashboard-egress-manual"
    egress_history = state_dir / ".dashboard-egress-last.json"

    op_lock = threading.Lock()
    diag_lock = threading.Lock()
    cancel_event = threading.Event()
    op_state = {
        "generation": read_lifecycle_epoch(lock_path),
        "operation": None,
        "active_thread": None,
        "proc": None,
        "shutting_down": False,
    }

    diag_commands = {
        "/api/egress": ((host_files / "open-claude-browser.sh", "--egress-json"), 45),
        "/api/firefox-audit": (
            (sys.executable, "-I", str(host_files / "guest-firefox-audit.py"), "--mode", "local", str(state_dir)),
            65,
        ),
        "/api/firefox-audit-stun": (
            (sys.executable, "-I", str(host_files / "guest-firefox-audit.py"), "--mode", "stun", str(state_dir)),
            85,
        ),
    }

    def probe_external_lock():
        try:
            st = os.lstat(lock_path)
            if not stat.S_ISREG(st.st_mode):
                return True
        except FileNotFoundError:
            return False
        except OSError:
            return True

        fd = None
        try:
            fd = os.open(lock_path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except OSError as err:
                if err.errno in (errno.EAGAIN, errno.EWOULDBLOCK, errno.EACCES):
                    return True
                return True
            try:
                fcntl.flock(fd, fcntl.LOCK_UN)
            except OSError:
                pass
            return False
        except FileNotFoundError:
            return False
        except OSError:
            return True
        finally:
            if fd is not None:
                try:
                    os.close(fd)
                except OSError:
                    pass

    def snapshot_control_state():
        with op_lock:
            op_pub = _public_operation(op_state["operation"])
            own_running = op_pub is not None and op_pub["state"] == "running"
            in_mem_gen = op_state["generation"]
        ext_lock = False if own_running else probe_external_lock()
        file_epoch = read_lifecycle_epoch(lock_path)
        with op_lock:
            if file_epoch > op_state["generation"]:
                op_state["generation"] = file_epoch
            gen = max(op_state["generation"], in_mem_gen, file_epoch)
            op_pub = _public_operation(op_state["operation"])
        return gen, op_pub, ext_lock

    def run_lifecycle_waiter(op, proc, action, lock_fd, lock_rdonly, initial_epoch_err, lease):
        timed_out = False
        canceled = False
        stderr_chunks = []

        def _drain_stderr():
            total = 0
            try:
                while True:
                    chunk = proc.stderr.read(4096)
                    if not chunk:
                        break
                    if total < 65536:
                        stderr_chunks.append(chunk)
                        total += len(chunk)
            except OSError:
                pass

        err_thread = threading.Thread(target=_drain_stderr, daemon=True)
        err_thread.start()
        try:
            if action == "vm_start":
                timeout = float(os.environ.get("SANDBOX_VM_START_TIMEOUT", "130"))
                deadline = time.monotonic() + timeout
                while True:
                    if cancel_event.is_set():
                        canceled = True
                        break
                    if proc.poll() is not None:
                        break
                    rem = deadline - time.monotonic()
                    if rem <= 0:
                        timed_out = True
                        break
                    cancel_event.wait(min(0.05, rem))
                if canceled or timed_out or proc.poll() is None:
                    pgid = proc.pid
                    try:
                        os.killpg(pgid, signal.SIGTERM)
                    except ProcessLookupError:
                        pass
                    except OSError:
                        try:
                            proc.terminate()
                        except ProcessLookupError:
                            pass
                    kill_deadline = time.monotonic() + 3.0
                    while time.monotonic() < kill_deadline:
                        if proc.poll() is None:
                            try:
                                proc.wait(timeout=0.05)
                            except subprocess.TimeoutExpired:
                                pass
                        if proc.poll() is not None:
                            try:
                                os.killpg(pgid, 0)
                            except (ProcessLookupError, PermissionError):
                                break
                        time.sleep(0.02)
                    else:
                        try:
                            os.killpg(pgid, signal.SIGKILL)
                        except ProcessLookupError:
                            pass
                        except OSError:
                            try:
                                proc.kill()
                            except ProcessLookupError:
                                pass
                        if proc.poll() is None:
                            proc.wait()
                        pg_wait = time.monotonic() + 1.0
                        while time.monotonic() < pg_wait:
                            try:
                                os.killpg(pgid, 0)
                            except (ProcessLookupError, PermissionError):
                                break
                            time.sleep(0.02)
            else:
                # Never kill ctl.sh vm-stop early: let its bounded stop finish and cut launchd units.
                proc.wait()
            err_thread.join(timeout=1)
            try:
                proc.stderr.close()
            except OSError:
                pass
        except Exception as err:
            stderr_chunks.append(str(err))
            if proc.poll() is None:
                try:
                    os.killpg(proc.pid, signal.SIGTERM)
                except (ProcessLookupError, OSError):
                    pass
                try:
                    proc.wait(timeout=3)
                except subprocess.TimeoutExpired:
                    try:
                        os.killpg(proc.pid, signal.SIGKILL)
                    except (ProcessLookupError, OSError):
                        pass
                    proc.wait()
        finally:
            rc = proc.returncode if proc.returncode is not None else (124 if timed_out else (143 if canceled else 1))
            finished = now()
            elapsed = round(max(0.0, time.monotonic() - op["_started_mono"]), 2)
            stderr_out = "".join(stderr_chunks)
            with op_lock:
                epoch_err = initial_epoch_err
                if lock_fd is not None:
                    if lock_rdonly:
                        end_gen = op_state["generation"] + 1
                    else:
                        try:
                            end_gen = bump_lifecycle_epoch(lock_fd, floor=op_state["generation"])
                        except OSError as err:
                            epoch_err = True
                            end_gen = op_state["generation"] + 1
                            _safe_stderr(f"status-panel warning: failed to write lifecycle epoch ({err})")
                    try:
                        fcntl.flock(lock_fd, fcntl.LOCK_UN)
                    except OSError:
                        pass
                    try:
                        os.close(lock_fd)
                    except OSError:
                        pass
                else:
                    end_gen = op_state["generation"] + 1
                if rc == 0 and not timed_out and not canceled and epoch_err:
                    rc = 1
                op["finished_at"] = finished
                op["elapsed_sec"] = elapsed
                op["exit_code"] = rc
                if rc == 0 and not timed_out and not canceled:
                    op["state"] = "succeeded"
                    op["error"] = None
                else:
                    op["state"] = "failed"
                    op["error"] = _map_op_error(action, rc, stderr_out, timed_out)
                op_state["generation"] = max(op_state["generation"], end_gen)
                op_state["proc"] = None
                if lease is not None:
                    lease.close()
                op_state["active_thread"] = None

    class Panel:
        can_probe = staticmethod(auto_egress_allowed)

        def shutdown(self):
            with op_lock:
                op_state["shutting_down"] = True
                active_thread = op_state["active_thread"]
                active_action = op_state["operation"]["action"] if op_state["operation"] else None
                active_proc = op_state["proc"]
                if active_action == "vm_start":
                    cancel_event.set()
            if active_action == "vm_start" and active_proc is not None and active_proc.returncode is None:
                try:
                    os.killpg(active_proc.pid, signal.SIGTERM)
                except (ProcessLookupError, OSError):
                    pass
            return active_thread

        def operation(self):
            gen, op_pub, ext_lock = snapshot_control_state()
            return {"generation": gen, "operation": op_pub, "external_lock": ext_lock}

        def running(self):
            with op_lock:
                return op_state["active_thread"] is not None

        def handle_vm_lifecycle(self, action, authorized, lease):
            if not writable:
                return 403, {"error": "read_only"}
            if not authorized:
                return 403, {"error": "write_forbidden"}

            cli_arg = "vm-start" if action == "vm_start" else "vm-stop"
            with op_lock:
                if op_state["shutting_down"]:
                    return 503, {"error": "shutting_down"}
                cur = op_state["operation"]
                if cur is not None and cur["state"] == "running":
                    return 409, {
                        "error": "operation_in_progress",
                        "operation": _public_operation(cur),
                        "external_lock": False,
                        "generation": op_state["generation"],
                    }

                lock_fd = None
                lock_rdonly = False
                initial_epoch_err = False
                try:
                    lock_fd = os.open(
                        lock_path,
                        os.O_RDWR | os.O_CREAT | getattr(os, "O_NOFOLLOW", 0),
                        0o600,
                    )
                except OSError as open_err:
                    if action == "vm_stop" and open_err.errno in (errno.EACCES, errno.EROFS, errno.ENOSPC, errno.EPERM):
                        try:
                            st_path = os.lstat(lock_path)
                        except FileNotFoundError:
                            st_path = None
                        except OSError:
                            return 503, {"error": "lock_unavailable"}
                        if st_path is not None and not stat.S_ISREG(st_path.st_mode):
                            return 503, {"error": "lock_unavailable"}
                        _safe_stderr(f"status-panel warning: lock open failed ({open_err}); continuing emergency vm-stop")
                        initial_epoch_err = True
                        if st_path is not None:
                            try:
                                lock_fd = os.open(lock_path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
                                lock_rdonly = True
                            except OSError:
                                lock_fd = None
                    else:
                        return 503, {"error": "lock_unavailable"}

                if lock_fd is not None:
                    try:
                        st = os.fstat(lock_fd)
                        if not stat.S_ISREG(st.st_mode):
                            os.close(lock_fd)
                            return 503, {"error": "lock_unavailable"}
                        if not lock_rdonly:
                            try:
                                os.fchmod(lock_fd, 0o600)
                            except OSError as chmod_err:
                                if action != "vm_stop":
                                    raise
                                _safe_stderr(f"status-panel warning: lock chmod failed ({chmod_err}); continuing vm-stop")
                                initial_epoch_err = True
                        locked = False
                        for attempt in range(3):
                            try:
                                fcntl.flock(lock_fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                                locked = True
                                break
                            except OSError as err:
                                if err.errno in (errno.EAGAIN, errno.EWOULDBLOCK, errno.EACCES):
                                    if attempt < 2:
                                        time.sleep(0.002)
                                else:
                                    raise
                        if not locked:
                            os.close(lock_fd)
                            file_ep = read_lifecycle_epoch(lock_path)
                            if file_ep > op_state["generation"]:
                                op_state["generation"] = file_ep
                            return 409, {
                                "error": "operation_in_progress",
                                "operation": _public_operation(cur),
                                "external_lock": True,
                                "generation": op_state["generation"],
                            }
                    except OSError:
                        try:
                            os.close(lock_fd)
                        except OSError:
                            pass
                        return 503, {"error": "lock_unavailable"}

                if lock_fd is not None and not lock_rdonly:
                    try:
                        gen = bump_lifecycle_epoch(lock_fd, floor=op_state["generation"])
                    except OSError as err:
                        _safe_stderr(f"status-panel warning: failed to write lifecycle epoch ({err})")
                        initial_epoch_err = True
                        gen = op_state["generation"] + 1
                else:
                    gen = op_state["generation"] + 1
                started_mono = time.monotonic()
                op = {
                    "id": secrets.token_hex(8),
                    "action": action,
                    "state": "running",
                    "started_at": now(),
                    "finished_at": None,
                    "elapsed_sec": 0.0,
                    "exit_code": None,
                    "error": None,
                    "_started_mono": started_mono,
                }
                child_env = dict(env)
                if lock_fd is not None:
                    child_env["_SANDBOX_LOCK_SUPERVISED"] = "1"
                else:
                    child_env.pop("_SANDBOX_LOCK_SUPERVISED", None)
                child_env.pop("SANDBOX_LIFECYCLE_LOCK_FD", None)
                try:
                    proc = subprocess.Popen(
                        [str(state_dir / "ctl.sh"), cli_arg],
                        stdin=subprocess.DEVNULL,
                        stdout=subprocess.DEVNULL,
                        stderr=subprocess.PIPE,
                        text=True,
                        env=child_env,
                        close_fds=True,
                        start_new_session=True,
                    )
                except OSError:
                    if lock_fd is not None:
                        if not lock_rdonly:
                            try:
                                op_state["generation"] = bump_lifecycle_epoch(lock_fd, floor=gen)
                            except OSError:
                                pass
                        try:
                            fcntl.flock(lock_fd, fcntl.LOCK_UN)
                        except OSError:
                            pass
                        os.close(lock_fd)
                    return 503, {"error": "start_failed" if action == "vm_start" else "stop_failed"}

                op_state["generation"] = gen
                op_state["operation"] = op
                op_state["proc"] = proc
                waiter = threading.Thread(
                    target=run_lifecycle_waiter,
                    args=(op, proc, action, lock_fd, lock_rdonly, initial_epoch_err,
                          lease.pop_all() if lease is not None else None),
                    daemon=False,
                )
                op_state["active_thread"] = waiter
                waiter.start()
                return 202, {"operation": _public_operation(op), "generation": gen}

        def dispatch(self, path, *, authorized, lease=None):
            code, data = self._dispatch(path, authorized=authorized, lease=lease)
            if observe and (path in diag_commands or path in ("/api/status", "/api/egress/auto")):
                observe(path, code, data)
            return code, data

        def _dispatch(self, path, *, authorized, lease):
            if path == "/api/operation":
                return 200, self.operation()

            if path == "/api/vm/start":
                return self.handle_vm_lifecycle("vm_start", authorized, lease)
            if path == "/api/vm/stop":
                return self.handle_vm_lifecycle("vm_stop", authorized, lease)

            if path in ("/api/egress/auto/on", "/api/egress/auto/off"):
                if not writable or not authorized:
                    return 403, {"error": "write_forbidden"}
                auto = path.endswith("/on")
                try:
                    if auto:
                        manual_egress.unlink(missing_ok=True)
                    else:
                        os.close(os.open(manual_egress, os.O_CREAT | os.O_WRONLY | os.O_NOFOLLOW, 0o600))
                except OSError:
                    return 503, {"error": "preference_failed"}
                return 200, {"auto_egress": auto}

            if path == "/api/status":
                start_epoch, _, _ = snapshot_control_state()
                for attempt in range(2):
                    try:
                        result = subprocess.run(
                            (host_files / "ctl.sh", "status", "--json"),
                            capture_output=True, text=True, env=env, timeout=35, check=True,
                        )
                        payload = json.loads(result.stdout)
                        if not isinstance(payload, dict):
                            raise ValueError("invalid collector response")
                    except subprocess.TimeoutExpired:
                        return 504, {"error": "timeout"}
                    except (OSError, ValueError, subprocess.SubprocessError):
                        return 503, {"error": "collector_unavailable"}
                    # Deployed ctl.sh versions need not report the KeepAlive switch.
                    try:
                        (state_dir / ".tunnel-enabled").lstat()
                        tunnel_enabled = True
                    except FileNotFoundError:
                        tunnel_enabled = False
                    except OSError:
                        tunnel_enabled = None
                    end_epoch, end_op, end_ext = snapshot_control_state()
                    if (attempt or end_epoch == start_epoch or end_ext
                            or (end_op is not None and end_op["state"] == "running")):
                        break
                    start_epoch = end_epoch
                payload.setdefault("checked_at", now())
                payload["stale"] = end_epoch != start_epoch
                payload["panel"] = {
                    "writable": writable,
                    "mode": mode,
                    "generation": start_epoch,
                    "current_generation": end_epoch,
                    "auto_egress": not manual_egress.exists(),
                    "tunnel_enabled": tunnel_enabled,
                }
                try:
                    with os.fdopen(os.open(egress_history, os.O_RDONLY | os.O_NOFOLLOW), "rb") as history:
                        previous = json.loads(history.read(8192))
                    if isinstance(previous, dict) and previous.get("checked_at") and previous.get("status") in ("pass", "fail", "unknown"):
                        payload["last_egress"] = previous
                except (OSError, ValueError):
                    pass
                payload["operation"] = end_op
                payload["external_lock"] = end_ext
                return 200, payload

            automatic = path == "/api/egress/auto"
            if automatic:
                if not writable or not authorized:
                    return 403, {"error": "write_forbidden"}
                path = "/api/egress"
            diag_spec = diag_commands.get(path)
            if diag_spec is None:
                return 404, {"error": "not_found"}

            start_epoch, op_pub, ext_lock = snapshot_control_state()
            if (op_pub is not None and op_pub["state"] == "running") or ext_lock:
                return 409, {
                    "error": "operation_in_progress",
                    "stale": False,
                    "operation": op_pub,
                    "external_lock": ext_lock,
                    "generation": start_epoch,
                }
            if not diag_lock.acquire(blocking=False):
                return 409, {"error": "busy"}
            try:
                start_epoch, op_pub, ext_lock = snapshot_control_state()
                if (op_pub is not None and op_pub["state"] == "running") or ext_lock:
                    return 409, {
                        "error": "operation_in_progress",
                        "stale": False,
                        "operation": op_pub,
                        "external_lock": ext_lock,
                        "generation": start_epoch,
                    }
                stun = path == "/api/firefox-audit-stun"
                launch = writable and authorized and (stun or path == "/api/firefox-audit")
                if automatic or stun or launch:
                    code, status = self.dispatch("/api/status", authorized=authorized)
                    if (code != 200 or status["stale"] or status["external_lock"]
                            or (environment is not None and status.get("environment") != environment)
                            or (status["operation"] or {}).get("state") == "running"
                            or status["panel"]["generation"] != start_epoch
                            or (automatic and not status["panel"]["auto_egress"]) or not auto_egress_allowed(status)):
                        if automatic or stun:
                            return 409, {"error": "isolation_unverified"}
                        # Even a local audit would check the public exit before a temporary launch.
                        launch = False
                command, cmd_timeout = diag_spec
                if launch:
                    command = (*command, "--start-if-needed")
                    # STUN: config + VM + existing session + egress + temporary session, plus cleanup.
                    cmd_timeout = 215 if stun else 195
                result = subprocess.run(command, capture_output=True, text=True, env=env, timeout=cmd_timeout, check=True)
                payload = json.loads(result.stdout)
                if not isinstance(payload, dict):
                    raise ValueError("invalid collector response")
                end_epoch, end_op, end_ext = snapshot_control_state()
                if end_epoch != start_epoch or (end_op is not None and end_op["state"] == "running") or end_ext:
                    return 409, {
                        "error": "operation_in_progress",
                        "stale": True,
                        "generation": end_epoch,
                        "operation": end_op,
                        "external_lock": end_ext,
                    }
                if path in ("/api/firefox-audit", "/api/firefox-audit-stun"):
                    payload["webrtc"] = firefox_webrtc(payload, path == "/api/firefox-audit-stun")
                payload["checked_at"] = now()
                payload["generation"] = start_epoch
                if path == "/api/egress":
                    actual, expected = payload.get("actual"), payload.get("expected")
                    if isinstance(actual, dict) and isinstance(expected, dict) and any(
                            actual.get(k) and expected.get(k) and actual[k] != expected[k] for k in ("ip", "timezone")):
                        payload.update(status="fail", reason="mismatch")
                    if writable and authorized and payload.get("status") != "not_run":
                        try:
                            with tempfile.NamedTemporaryFile(mode="w", dir=state_dir, delete=False) as tmp:
                                try:
                                    json.dump(payload, tmp)
                                    tmp.flush()
                                    os.replace(tmp.name, egress_history)
                                finally:
                                    Path(tmp.name).unlink(missing_ok=True)
                        except OSError:
                            payload["history_saved"] = False
            except subprocess.TimeoutExpired:
                return 504, {"error": "timeout"}
            except (OSError, ValueError, subprocess.SubprocessError):
                return 503, {"error": "collector_unavailable"}
            else:
                return 200, payload
            finally:
                diag_lock.release()

    return Panel()


def serve(state_dir, open_browser, write_token_file=None):
    writable = HOST_FILES.resolve() == state_dir.resolve()
    mode = "control" if writable else "readonly"
    nonce = secrets.token_urlsafe(24)
    write_token = secrets.token_urlsafe(32) if writable else None

    if write_token_file is not None and writable:
        fd = os.open(
            write_token_file,
            os.O_WRONLY | os.O_CREAT | os.O_TRUNC | getattr(os, "O_NOFOLLOW", 0),
            0o600,
        )
        try:
            os.fchmod(fd, 0o600)
            os.write(fd, (write_token + "\n").encode("utf-8"))
        finally:
            os.close(fd)

    page = render_page(nonce, mode)
    panel = create_panel(state_dir, writable=writable)

    class Handler(BaseHTTPRequestHandler):
        def setup(self):
            self.request.settimeout(5)
            super().setup()

        def log_message(self, *_args):
            pass

        def send_payload(self, status, content_type, content):
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(content)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Referrer-Policy", "no-referrer")
            self.send_header("Content-Security-Policy", content_security_policy(nonce))
            self.end_headers()
            self.wfile.write(content)

        def send_json(self, status, payload):
            self.send_payload(status, "application/json; charset=utf-8", json.dumps(payload).encode())

        def do_GET(self):
            if self.headers.get_all("Host") != [host]:
                self.send_json(403, {"error": "forbidden"})
            elif self.path == "/":
                self.send_payload(200, "text/html; charset=utf-8", page)
            else:
                self.send_json(404, {"error": "not_found"})

        def has_write_token(self):
            tokens = self.headers.get_all("X-Panel-Write-Token") or []
            return len(tokens) == 1 and bool(write_token) and secrets.compare_digest(tokens[0], write_token)

        def do_POST(self):
            if (
                self.headers.get_all("Host") != [host]
                or self.headers.get_all("Origin") != [origin]
                or self.headers.get_all("X-Panel-Nonce") != [nonce]
            ):
                self.send_json(403, {"error": "forbidden"})
                return
            if self.headers.get_all("Content-Length") not in (None, ["0"]) or self.headers.get("Transfer-Encoding"):
                self.send_json(400, {"error": "invalid_request"})
                return

            self.send_json(*panel.dispatch(self.path, authorized=self.has_write_token()))

    stop_event = threading.Event()

    def request_shutdown(_signum=None, _frame=None):
        stop_event.set()

    signal.signal(signal.SIGINT, request_shutdown)
    signal.signal(signal.SIGTERM, request_shutdown)

    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
        server.daemon_threads = True
        host = f"127.0.0.1:{server.server_port}"
        origin = f"http://{host}"
        print(origin, flush=True)
        launch_url = f"{origin}/#write={write_token}" if writable else origin
        if open_browser:
            subprocess.run(["/usr/bin/open", launch_url], check=False)
        elif writable and sys.stdout.isatty():
            try:
                with open("/dev/tty", "w", encoding="utf-8") as tty:
                    tty.write(f"Dashboard control URL: {launch_url}\n")
            except OSError:
                pass

        srv_thread = threading.Thread(target=server.serve_forever, daemon=True)
        srv_thread.start()
        try:
            while not stop_event.is_set():
                stop_event.wait(0.25)
        except KeyboardInterrupt:
            pass
        finally:
            active_thread = panel.shutdown()
            server.shutdown()
            srv_thread.join(timeout=5)
            if active_thread is not None:
                active_thread.join()


if __name__ == "__main__":
    if len(sys.argv) == 3 and sys.argv[1] == "--client" and sys.argv[2] in ("status", "records", "probe", "tunnel"):
        try:
            client_command(sys.argv[2])
        except CLIENT_ERRORS as error:
            if sys.argv[2] == "tunnel":
                (HOST_FILES / ".tunnel-enabled").unlink(missing_ok=True)
            if sys.argv[2] == "records":
                print('clash\t{"clash_rules":{"status":"fail","value":"invalid_route"},"clash_connections":{"status":"unknown"}}')
            else:
                print(str(error) if isinstance(error, ClientError) else
                      "请检查本机代理、授权及首跳绑定，重载后请重新选择节点。", file=sys.stderr)
            sys.exit(1)
        sys.exit(0)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("state_dir", type=Path, nargs="?", help="deployed state directory containing env.sh")
    parser.add_argument("--no-open", action="store_true", help="print the URL instead of opening a browser")
    parser.add_argument("--write-token-file", type=Path, help=argparse.SUPPRESS)
    parser.add_argument("--pack", metavar="ENVIRONMENT", help=argparse.SUPPRESS)
    parser.add_argument("--ready", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--json", action="store_true", help=argparse.SUPPRESS)
    args = parser.parse_args()
    if args.ready and args.state_dir is not None:
        sys.exit(report_readiness(args.state_dir, args.json))
    elif args.pack:
        print(json.dumps(pack_status(args.pack)))
    elif args.state_dir is None or not (args.state_dir / "env.sh").is_file():
        parser.error("a state directory with env.sh is required")
    else:
        serve(args.state_dir.resolve(), not args.no_open, write_token_file=args.write_token_file)
