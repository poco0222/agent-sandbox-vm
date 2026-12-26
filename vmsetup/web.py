"""Serve the local and VM management console on IPv4 loopback."""

import argparse
from collections import Counter
from contextlib import ExitStack
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import hmac
import ipaddress
import json
import os
from pathlib import Path
import re
import secrets
import shlex
import signal
import socket
import subprocess
import threading
import time

from . import SetupError, egress, engine, guest, guest_assets, hosts, instances, local, maintenance, release, checkup, acceptance
from .network_probe import panel

MAX_BODY = 96 * 1024
PREVIEW_TTL = 15 * 60
READINESS_TTL = 180
SLUG = re.compile(r"[a-z][a-z0-9]*(?:-[a-z0-9]+)*\Z")
PROXY_TYPE = re.compile(r"[a-z][a-z0-9-]{0,31}\Z")
STATES = {"idle", "running", "failed", "complete", "action_required"}
STEP_STATES = STATES | {"pending", "skipped"}
FORBIDDEN_PROXY_KEYS = {
    "dialer-proxy", "proxy", "proxy-group", "proxy-groups", "proxy-providers", "proxies",
    "rules", "rule-providers", "routing-mark", "interface-name", "tun", "dns",
    "listeners", "external-controller", "external-controller-unix", "external-controller-pipe",
    "external-ui", "external-ui-url", "mode", "hosts", "script", "routing-table", "mptcp",
}
OFFLINE_ASSETS = {"lima", "image", "mihomo", "claude"}


class RequestError(Exception):
    def __init__(self, message, status=400, *, changed=False):
        super().__init__(message)
        self.status = status
        self.changed = changed


class ControlUnavailable(RequestError):
    def __init__(self, message):
        super().__init__(message + " 暂时无法在此查看实例状态或启停 VM。", 503)


def deployment_lock(env, lease, *, create=False):
    try:
        ledger = engine._directory(env)
    except (OSError, SetupError):
        raise ControlUnavailable("部署目录不可信或无法访问，请核对 vm-setup 和本实例目录的归属、权限（0700）及链接。") from None
    try:
        if create and ledger is None:
            raise SetupError
        return ledger, ledger is None or lease.enter_context(engine._instance_lock(ledger, create=create))
    except (OSError, SetupError):
        raise ControlUnavailable("无法核实该实例的部署锁。请核对 run.lock 的归属、权限（0600）及链接，勿删除正在使用的锁。") from None


def fields(data, allowed, required=()):
    if not isinstance(data, dict) or data.keys() - set(allowed) or set(required) - data.keys():
        raise RequestError("请求字段不完整或包含未知设置。")


def value_text(value, limit, message):
    if (not isinstance(value, str) or not value.strip() or len(value) > limit
            or any(ord(char) < 32 or 127 <= ord(char) <= 159 for char in value)):
        raise RequestError(message)
    return value


def instance(value):
    value = value_text(value, 32, "请填写不超过 32 个字符的小写实例名。")
    if not SLUG.fullmatch(value) or value == "example":
        raise RequestError("实例名只接受以小写字母开头的字母、数字和连字符。example 为保留名称。")
    return value


def absolute_path(value):
    value = value_text(value, 4096, "请填写有效的本机绝对路径。")
    if not value.startswith("/") or ".." in Path(value).parts:
        raise RequestError("请填写有效的本机绝对路径。")
    return value


def ipv4(value, message):
    try:
        return str(ipaddress.IPv4Address(value_text(value, 15, message)))
    except ipaddress.AddressValueError:
        raise RequestError(message) from None


def no_duplicate_keys(pairs):
    output = {}
    for key, value in pairs:
        if key in output:
            raise ValueError("duplicate field")
        output[key] = value
    return output


def reject_constant(_value):
    raise ValueError("invalid number")


def load_json(data):
    return json.loads(data, object_pairs_hook=no_duplicate_keys, parse_constant=reject_constant)


# Check the YAML shape before converting it, so aliases, extra documents and duplicate keys fail closed.
YAML_TO_JSON = """
tree = Psych.parse_stream(STDIN.read)
abort unless tree.children.size == 1
def check(node, depth = 0)
  abort if depth > 16 || node.is_a?(Psych::Nodes::Alias) || (node.respond_to?(:anchor) && node.anchor)
  if node.is_a?(Psych::Nodes::Mapping)
    keys = node.children.each_slice(2).map do |key, _|
      abort unless key.is_a?(Psych::Nodes::Scalar) && key.value != '<<'
      key.value
    end
    abort unless keys.uniq == keys
  end
  (node.children || []).each { |child| check(child, depth + 1) }
end
check(tree)
puts JSON.generate(YAML.safe_load(tree.to_yaml))
"""


def imported_proxy(raw):
    message = "请提供一个有效的 Mihomo 单节点 JSON 或 YAML。"
    if not isinstance(raw, str) or not raw.strip() or len(raw) > 48 * 1024:
        raise RequestError(message)
    try:
        if raw.lstrip().startswith(("{", "[")):
            data = load_json(raw)
        else:
            result = subprocess.run(
                ["/usr/bin/ruby", "-ryaml", "-rjson", "-e", YAML_TO_JSON],
                input=raw.encode(), stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                env={"PATH": "/usr/bin:/bin"}, timeout=4, check=True,
            )
            data = load_json(result.stdout)
        if isinstance(data, dict) and data.keys() == {"proxies"}:
            data = data["proxies"]
            if not isinstance(data, list):
                raise ValueError("invalid node list")
        if isinstance(data, list) and len(data) == 1:
            return data[0]
        return data
    except (OSError, ValueError, RecursionError, subprocess.SubprocessError):
        raise RequestError(message) from None


def check_proxy_values(value, label, depth=0):
    if depth > 14:
        raise RequestError(f"{label}节点配置层级过深。")
    if isinstance(value, dict):
        for key, child in value.items():
            value_text(key, 128, f"{label}节点配置字段无效。")
            if key.lower().replace("_", "-") in FORBIDDEN_PROXY_KEYS:
                raise RequestError(f"{label}配置只能包含一个代理节点。请移除路由、拨号链和全局设置。")
            check_proxy_values(child, label, depth + 1)
    elif isinstance(value, list):
        for child in value:
            check_proxy_values(child, label, depth + 1)


def proxy_input(body, key):
    imported = key + "_import"
    label = "首跳" if key == "first_hop" else "落地"
    if (key in body) == (imported in body):
        raise RequestError(f"请选择填写或导入{label}配置。")
    node = body[key] if key in body else imported_proxy(body[imported])
    if not isinstance(node, dict) or not {"type", "server", "port"} <= node.keys():
        raise RequestError(f"{label}节点需要协议、连接地址和端口。")
    check_proxy_values(node, label)
    protocol, port = node["type"], node["port"]
    if (not isinstance(protocol, str) or not PROXY_TYPE.fullmatch(protocol) or protocol in {"direct", "reject"}
            or type(port) is not int or not 1 <= port <= 65535):
        raise RequestError(f"请检查{label}节点的协议和端口。")
    return node


def deployment_request(body, *, automatic=False):
    custom = automatic and isinstance(body, dict) and bool(body.keys() & {"first_hop", "first_hop_import"})
    required = ("env", "mounts") if custom else ("env", "subscription", "node", "mounts")
    client = automatic and isinstance(body, dict) and "client" in body
    if client:
        required = ("env", "mounts", "client", "node")
    if not automatic:
        required += ("egress_ip", "timezone")
    source = ("first_hop", "first_hop_import") if custom else ("subscription_file",)
    if client:
        source = ()
    legacy = () if automatic else ("agentspeed", "assets")
    fields(body, (*required, "landing", "landing_import", *source, *legacy), required)
    landing = proxy_input(body, "landing")
    if not automatic:
        landing["server"] = ipv4(landing["server"], "落地节点的连接地址须为 IPv4。")
    paths = body["mounts"]
    if not isinstance(paths, list) or len(paths) > 32:
        raise RequestError("最多可指定 32 个只读目录。")
    # Older pages explicitly send false. Never enable the retired installer.
    if body.get("agentspeed", False) is not False:
        raise RequestError("不再支持安装采集组件，请刷新页面。")
    output = {
        "env": instance(body["env"]),
        "landing": landing,
        "mounts": [absolute_path(path) for path in paths],
        "maintenance": False,
    }
    if client:
        if (not isinstance(body["client"], str) or body["client"] not in panel.CLIENTS
                or not isinstance(body["node"], str) or not re.fullmatch(r"[0-9a-f]{64}", body["node"])):
            raise RequestError("请重新选择运行中的客户端和首跳节点。")
        output.update(client=body["client"], node=body["node"])
    elif custom:
        output["first_hop"] = proxy_input(body, "first_hop")
    else:
        output["subscription"] = value_text(body["subscription"], 512, "请选择订阅。")
        output["node"] = value_text(body["node"], 1024, "请选择具体首跳节点。")
    if not automatic:
        output["egress_ip"] = ipv4(body["egress_ip"], "预期公网出口须为 IPv4。")
        output["timezone"] = value_text(body["timezone"], 128, "请填写 IANA 时区。")
    if "subscription_file" in body:
        output["subscription_file"] = absolute_path(body["subscription_file"])
    if "assets" in body:
        assets = body["assets"]
        fields(assets, OFFLINE_ASSETS)
        for asset in assets.values():
            fields(asset, ("path", "sha256"), ("path", "sha256"))
            absolute_path(asset["path"])
            if not isinstance(asset["sha256"], str) or not re.fullmatch(r"[A-Fa-f0-9]{64}", asset["sha256"]):
                raise RequestError("离线材料须包含 64 位十六进制 SHA-256。")
        output["assets"] = assets
    return output


def public_text(value, fallback="", *, hide_paths=True):
    if not isinstance(value, str) or len(value) > 6000:
        return fallback
    value = re.sub(r"[\x00-\x09\x0b-\x1f\x7f]", " ", value)
    value = re.sub(r"\b[a-zA-Z][a-zA-Z0-9+.-]*://[^\s<>　，。；]+", "[链接已隐藏]", value)
    if hide_paths:
        value = re.sub(r"(?<![\w/])(?:~?/)[^\s<>][^\n]*", "[路径已隐藏]", value)
    return "\n".join(
        "[敏感细节已隐藏]" if re.search(
            r"(?i)\b(?:password|passwd|token|secret|uuid|credential|authorization|private[-_ ]key)\b\s*[:=]|"
            r"(?:密码|密钥|令牌|凭据)\s*[:：=]|BEGIN [A-Z ]*PRIVATE KEY", line,
        ) else line
        for line in value.splitlines()
    ) or fallback


def public_record(record):
    state = record["state"]
    if state not in STATES:
        raise ValueError("invalid state")
    steps = [
        {"id": public_text(step.get("id"), "step"), "label": public_text(step.get("label"), "部署检查"),
         "state": step["state"] if step.get("state") in STEP_STATES else "pending",
         "message": public_text(step.get("message"))}
        for step in record["steps"]
    ]
    return {"state": state, "steps": steps, "deployed": record.get("deployed") is True,
            **(engine.deployment_evidence(record) if state == "complete" and record.get("deployed") is True else {}),
            "readiness": record.get("readiness"), "login": record.get("login")}


def local_request(body):
    if "dependencies" in body:
        fields(body, ("dependencies",))
        if body["dependencies"] is not True:
            raise RequestError("请重新确认安装。")
        return body
    fields(body, ("name", "resume", "choice_id", "egress_ip"), ("name", "resume"))
    if instance(body["name"]) in hosts.envs.RESERVED_NAMES:
        raise RequestError(hosts.envs.NAME_HINT)
    if type(body["resume"]) is not bool:
        raise RequestError("请重新选择部署方式。")
    if "choice_id" in body or "egress_ip" in body or not body["resume"]:
        if not re.fullmatch("[a-f0-9]{64}", value_text(body.get("choice_id"), 64, "请先选择出口。")):
            raise RequestError("出口选择无效。")
        ip = ipaddress.IPv4Address(ipv4(body.get("egress_ip"), "请填写预期的公网 IPv4。"))
        if ip.is_loopback or ip.is_unspecified or ip.is_multicast or ip.is_link_local:
            raise RequestError("请填写预期的公网 IPv4。")
    return body


def terminal_command(kind, name):
    home = Path.home().resolve()
    local.runtime.clean_path(str(home))
    if kind == "host":
        host = local.envs.managed(home, name)
        with checkup.exclusive():
            local.require_records(name)
            if local.status(name)["state"] not in ("idle", "complete"):
                raise RequestError("请先完成主机环境部署。", 409)
            row = hosts.inspect(host, None)
            if row.get("installHint"):
                raise RequestError(row["installHint"], 409)
            if row["checks"].get("network") is not True:
                raise RequestError(row.get("networkMessage") or "请先核对专用监听和 Clash 运行状态。", 409)
            if not row["ready"] or row["checks"].get("webrtc") is not True:
                raise RequestError("请先检查主机入口、网络和浏览器防护。", 409)
            profile, _, _, port, *_ = host.data()
            problem = hosts.network_problem(row, hosts.browser_state(profile, port)[0])
            if problem:
                raise RequestError(problem, 409)
            workspace = release.directory(home / "DevTools/workspaces" / ("claude-" + name))
            return ["/usr/bin/env", "-C", str(workspace), str(host.launcher)]

    with ExitStack() as lease:
        _, idle = deployment_lock(name, lease)
        target = instances.discover()[0].get(name)
        if not idle or not target or not maintenance.managed(name) or engine.status(name)["state"] not in ("idle", "complete"):
            raise RequestError("请先完成受管 VM 的部署。", 409)
        ctx, owner = maintenance.vm_context(name)
        state = ctx["state_dir"]
        ctl = state / "ctl.sh"
        if target.directory != state or not instances.trusted(ctl, private=True, executable=True):
            raise RequestError("无法确认 VM 启动入口。", 409)
        actual = guest.check_owned(ctx, owner)
        if actual[ctl] != guest.control_digest(ctx, ctl):
            raise RequestError("请停止 VM，在 VM 首页底部的「维护」中更新控制脚本。", 409)
        panel.readiness_epoch(state / ".vm-lifecycle.lock")
        if target.vm_state() != "Running":
            raise RequestError("请先启动 VM 并刷新状态。", 409)
        return [str(ctl), "claude"]


def open_terminal(argv):
    # Keep the program fixed and let Terminal create a new window.
    script = """on run argv
tell application id "com.apple.Terminal"
    do script (item 1 of argv)
    activate
end tell
end run"""
    try:
        subprocess.run(["/usr/bin/osascript", "-e", script, shlex.join(argv)],
                       stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                       env={"HOME": str(Path.home()), "PATH": "/usr/bin:/bin"}, timeout=20, check=True)
    except subprocess.TimeoutExpired:
        raise RequestError("等待终端超时，请先查看是否已打开，避免重复启动。", 504) from None
    except (OSError, subprocess.SubprocessError):
        raise RequestError("无法打开终端。请在系统设置的「隐私与安全性 → 自动化」中允许控制终端，或复制命令手动运行。", 503) from None


class Server(ThreadingHTTPServer):
    def __init__(self, engine):
        self.engine = engine
        self.lock = threading.RLock()
        self.nonce = secrets.token_urlsafe(24)
        self.route_key = secrets.token_bytes(32)
        self.write_token = secrets.token_urlsafe(32)
        self.page = panel.render_page(self.nonce, "console")
        self.panels = {}
        self.in_use = Counter()
        self.active_controls = 0
        self.readiness = {}
        self.host_checks = threading.Lock()
        self.host_seen = {}
        self.host_changes = {}
        self.host_epoch = Counter()
        self.tickets = {}
        self.invalid = {}
        self.job = self.local_job = None
        self.early_jobs = {}
        self.latest_tickets = {}
        self.terminal_flags = None
        self.next_terminal = 0
        self.verifying = self.checking = self.maintaining = False
        self.pending_online = None
        self.ny_guide = None
        self.last_activity = time.monotonic()
        self.thread = None
        self.stopping = False
        super().__init__(("127.0.0.1", 0), Handler)
        self.host = f"127.0.0.1:{self.server_port}"
        self.origin = f"http://{self.host}"
        self.launch_url = f"{self.origin}/#write={self.write_token}"

    def discard(self, ticket, reason="已使用"):
        self.tickets.pop(ticket, None)
        self.invalid[ticket] = reason
        if len(self.invalid) > 64:
            self.invalid.pop(next(iter(self.invalid)))

    def service_actions(self):
        # serve_forever calls this even when no requests arrive.
        with self.lock:
            now = time.monotonic()
            for ticket, item in list(self.tickets.items()):
                if item[1] <= now:
                    self.discard(ticket, "已过期")

    def issue(self, kind, *payload, ttl=None):
        if self.stopping:
            raise RequestError("控制台正在关闭。", 503)
        self.service_actions()
        if len(self.tickets) >= 32:
            self.discard(next(iter(self.tickets)), "已被较新的请求替换")
        ticket = secrets.token_urlsafe(24)
        self.tickets[ticket] = (kind, time.monotonic() + (PREVIEW_TTL if ttl is None else ttl), *payload)
        return ticket

    def lookup(self, kind, ticket):
        self.service_actions()
        if not isinstance(ticket, str) or len(ticket) > 128:
            raise RequestError("请重新获取有效票据。", 409)
        item = self.tickets.get(ticket)
        if not item or item[0] != kind:
            reason = self.invalid.get(ticket, "无效或服务已重启")
            raise RequestError(f"本次请求{reason}，请重新检查或预览。", 409)
        return item

    def invalidate_evidence(self, kind, name, *, online_only=False):
        if kind == "host":
            self.host_epoch[name] += 1
        # The synchronous observer may be reporting the failure of this acceptance itself.
        pending = self.pending_online
        if pending and pending[:2] == (kind, name) and pending[3] is not threading.current_thread():
            self.pending_online = None
        for ticket, item in list(self.tickets.items()):
            if item[0] == "accept" and item[2][:2] == (kind, name) and (not online_only or item[4]):
                self.discard(ticket, "对应环境已变化")

    def server_close(self):
        with self.lock:
            self.stopping = True
            self.tickets.clear()
            self.readiness.clear()
            waiters = [controller.shutdown() for controller in self.panels.values()]
        super().server_close()
        for waiter in waiters:
            if waiter is not None:
                waiter.join()

    def handle_error(self, _request, _address):
        # Request data and unexpected exception details must stay out of console logs.
        pass

    def catalog(self, source):
        try:
            sources = self.engine.catalog(source)
            return [{"id": item["id"], "label": item["label"], "nodes": item["nodes"]} for item in sources if item["nodes"]]
        except SetupError as error:
            raise RequestError(public_text(str(error), "未找到可用的首跳订阅。"), 422) from None
        except Exception:
            raise RequestError("无法读取兼容订阅。请检查文件格式、权限与本地缓存，再重新检测。", 422) from None

    def client_nodes(self, body):
        fields(body, ("client", "port", "secret"), ("client",))
        key = body["client"]
        if not isinstance(key, str) or key not in panel.CLIENTS:
            raise RequestError("请刷新代理客户端。")
        auth = None
        if "secret" in body or "port" in body:
            fields(body, ("client", "port", "secret"), ("client", "port", "secret"))
            auth = {"port": body["port"], "secret": body["secret"]}
        try:
            client = panel.Client(key, auth)
        except panel.ClientError as error:
            raise RequestError(str(error), 422) from None
        except panel.CLIENT_ERRORS:
            raise RequestError("无法核验本机客户端，请检查控制器状态和版本。", 422) from None
        if auth:
            try:
                path = panel.client_file(key)
                guest_assets.private_dir(path.parent)
                if os.path.lexists(path):
                    panel.client_credentials(key, validate_only=True)
                guest_assets.atomic_write(path, json.dumps(auth).encode())
            except panel.CLIENT_ERRORS:
                raise RequestError("无法安全保存授权，请核对本人专属授权目录与文件权限。", 422) from None
        return {"nodes": [{"value": value, "label": name} for value, name in client.nodes.items()]}

    def check_vm_intent(self, request):
        if "create" not in request:
            return
        env = request["env"]
        status = self.status(env, resolve=False)
        if request["create"]:
            if status["state"] != "idle":
                raise RequestError("已有同名 VM 任务，请从原环境继续或换名新建。", 409)
            try:
                engine.check_new_ledger(env)
                guest.check_new(env)
            except SetupError as error:
                raise RequestError(public_text(str(error), "无法确认名称可用，请核对原环境。"), 409) from None
            except hosts.INVALID:
                raise RequestError("已有同名实例或无法确认目录归属，请核对原环境或换名新建。", 409) from None
        elif (status.get("record_error") or status["state"] not in ("failed", "action_required", "complete")
              or (status["state"] == "complete" and not request.get("rebind"))):
            raise RequestError("原 VM 部署记录已变化，请刷新后从原环境继续。", 409)

    def auto_prepare(self, body, host, *, measure_only=False):
        if not isinstance(body, dict):
            raise RequestError("请提交一个节点。")
        body = dict(body)
        resume = body.pop("resume", None) if host else None
        manual_help = body.pop("manual_help", False) if host and not measure_only else False
        if type(manual_help) is not bool or (manual_help and resume is not True):
            raise RequestError("请先为主机环境预留手动接入端口。")
        rebind = not host and "rebind" in body
        if rebind and body.pop("rebind") is not True:
            raise RequestError("请从原实例重新选择首跳。")
        explicit = not host and "create" in body
        if explicit:
            create = body.pop("create")
            if type(create) is not bool or (create and rebind):
                raise RequestError("请确认是新建还是继续部署 VM。")
        seen = None if measure_only else body.pop("seen_exit", None)
        request = deployment_request(body, automatic=True)
        if explicit:
            request["create"] = create
        if rebind:
            request["rebind"] = True
        if host and "client" in request:
            raise RequestError("此客户端仅适用于 VM。")
        if request["mounts"]:
            raise RequestError("自动部署不接受新增共享目录。")
        if host and (((not measure_only or resume is not None) and type(resume) is not bool) or "subscription_file" in request
                     or request["env"] in hosts.envs.RESERVED_NAMES):
            raise RequestError("请检查主机名称和当前订阅。")
        with self.lock:
            if self.busy() or self.stopping:
                raise RequestError("请等待其他操作完成。", 409)
            self.checking = True
        try:
            if host:
                local.require_records(request["env"])
                candidate = hosts.envs.managed(Path.home().resolve(), request["env"])
                candidate.inspect()
                if candidate.external() or local.runtime.file_stat(candidate.config):
                    raise hosts.Problem("该环境已绑定出口，请在详情中继续，或换一个名称新建。")
                if resume is not None and bool(candidate.ownership()) != resume:
                    raise hosts.Problem("部署记录有变化，请刷新后从原环境继续。")
                if local.dependencies():
                    raise hosts.Problem("请先重新读取本机配置并准备所需应用。")
            else:
                self.check_vm_intent(request)
            measured = egress.measure(request)
            # The route contains credentials. Only return the public observation.
            observation = {"egress_ip": measured["egress_ip"], "timezone": measured["timezone"]}
            if "client" in request:
                identity = json.dumps([request["env"], request.get("create"), rebind, measured["source_digest"], measured["landing"]], sort_keys=True)
                observation["proof"] = hmac.digest(self.route_key, identity.encode(), "sha256").hex()
                if not measure_only and seen != observation:
                    raise RequestError("客户端、节点、落地或出口已变化，请重新检测。", 409, changed=True)
            meta = measured.pop("meta", {})
            if measure_only:
                return {**observation, "meta": meta}
            if seen is not None and seen != observation:
                raise RequestError("公网出口或时区已变化，请重新检测后再部署。", 409, changed=True)
            if host:
                _, result = self.prepare_local({"name": measured["env"], "resume": resume,
                                                "route": measured, "egress_ip": measured["egress_ip"]})
                if manual_help and result.get("manual") and result["action"] == "reload":
                    result = {**result, "guidance": egress.manual_guidance(request, measured)}
            else:
                self.check_vm_intent(measured)
                result = self.prepare(measured)
            return {**result, **observation, "meta": meta}
        except panel.MissingRule:
            raise RequestError("请先在客户端添加首跳规则，重载后刷新节点并重新检测。", 428) from None
        except hosts.Problem as error:
            raise RequestError(str(error), 422) from None
        except SetupError as error:
            raise RequestError(public_text(str(error), "未能确认双跳出口。"), 422) from None
        except hosts.INVALID:
            raise RequestError("请核对环境名称、配置及专用目录归属。", 422) from None
        finally:
            with self.lock:
                self.checking = False

    def prepare(self, request):
        try:
            plan = self.engine.preview(request)
            summary = plan["summary"]
            maintenance = plan["requires_maintenance"]
            guest_plan = plan["guest"]
            ports = guest_plan["ports"]
            mounts = plan["mounts"]
            clean = public_text(summary, hide_paths=False)
            if (not clean or clean != summary or type(maintenance) is not bool
                    or not isinstance(mounts, list) or not all(isinstance(m, str) and m
                        and public_text(m, hide_paths=False) == m for m in mounts)
                    or len(mounts) != len(request["mounts"])
                    or any(not Path(m).is_absolute() for m in mounts)
                    or len({plan["host_port"], *ports.values()}) != len(engine.GUEST_PORTS) + 1
                    or set(ports) != engine.GUEST_PORTS
                    or not all(type(v) is int and 0 < v <= 65535 for v in [plan["host_port"], *ports.values()])
                    or type(plan["host_requires_maintenance"]) is not bool
                    or type(guest_plan["requires_maintenance"]) is not bool
                    or maintenance != (plan["host_requires_maintenance"] or guest_plan["requires_maintenance"])):
                raise ValueError("invalid preview")
        except SetupError as error:
            raise RequestError(public_text(str(error), "离线预检未通过。"), 422) from None
        except Exception:
            raise RequestError("离线预检未通过。请检查落地配置、实例、只读目录与离线材料。", 422) from None
        with self.lock:
            ticket = self.issue("vm", request, plan)
        return {"ticket": ticket, "summary": clean, "requires_maintenance": maintenance,
                "host_maintenance": plan["host_requires_maintenance"], "vm_maintenance": guest_plan["requires_maintenance"],
                "mounts": mounts, "host_port": plan["host_port"], "ports": ports,
                **({} if "client" in request else {"landing_server": request["landing"]["server"]})}

    def revoke_host_drift(self, name, context, problem=False):
        changed = False
        pending = self.pending_online
        if pending and pending[:2] == ("host", name):
            before = pending[2]
            if (problem or not context or context[:2] != before[:2] or
                    not (context[3] == "stopped" or (context[3] == "matching" and context[-1])) or
                    (before[-1] and before[-1] != context[-1])):
                self.pending_online = None
                changed = True
            elif not before[-1] and context[-1]:
                # Browser sampling can open managed Chrome once. Pin its first observed root.
                self.pending_online = ("host", name, context, pending[3])
        for ticket, item in list(self.tickets.items()):
            if item[0] == "accept" and item[2][:2] == ("host", name):
                if context != item[3] or (item[4] and problem):
                    self.discard(ticket, "对应环境已变化")
                    changed = True
        return changed

    def observe_host(self, name, observation):
        """Commit one serialized local sample. Never publish the context or node digests."""
        context = observation.get("context")
        selection = observation.get("selection")
        problem = observation.get("problem", "")
        previous, nodes, issue = self.host_seen.get(name, (None, None, ""))
        self.host_seen[name] = context, selection, problem
        change = ""
        if not problem and previous and context:
            if nodes and selection and nodes[0] != selection[0]:
                change = "选中的落地或其参数已变化，请重新检测出口。"
            elif nodes and selection and nodes != selection:
                change = "中转已变化，落地选择未变。实际出口需重新检测。"
            elif previous[:2] != context[:2]:
                change = "本机配置或服务已重新加载，需重新检测出口。"
            elif previous[3:] != context[3:]:
                change = ("专用 Chrome 已退出。" if context[3] == "stopped" else "专用 Chrome 进程已变化。")
        if issue and not problem:
            change = "本机检查已恢复，旧实测已失效。如需确认出口，请重新检测。"

        changed = self.revoke_host_drift(name, context, problem) or bool(change or issue != problem)
        if changed:
            if problem and problem != issue:
                self.invalidate_evidence("host", name)
            else:
                self.host_epoch[name] += 1
            self.host_changes[name] = (self.host_epoch[name], time.monotonic() + 15, change)
        else:
            # Other visible tabs recheck after the first tab has consumed the transition.
            revision, expires, message = self.host_changes.get(name, (None, 0, ""))
            if revision == self.host_epoch[name] and expires > time.monotonic():
                change = message
        return dict(revision=self.host_epoch[name], changed=changed, change=change, problem=problem,
                    checks=observation.get("checks", {}), notice=observation.get("notice", ""))

    def host_api(self, path, body):
        if path == "/api/local/access":
            fields(body, ())
            notice, options, missing, order = hosts.access(Path.home().resolve())
            return {"notice": notice, "rules": missing, "ruleOrder": order,
                    "dependencies": any(not local.deps.installed(n) for n in local.deps.DOWNLOADS),
                    "listeners": [{"value": hmac.digest(self.route_key, key.encode(), "sha256").hex(),
                                   "label": public_text(group, "专用代理组") + f" · {port}"}
                                  for key, (port, group) in options.items()]}
        if path == "/api/local/connect":
            fields(body, ("name", "listener", "confirmed"), ("name", "listener", "confirmed"))
            name = instance(body["name"])
            if body["confirmed"] is not True or name in hosts.envs.RESERVED_NAMES:
                raise RequestError("请确认联网实测并使用可用的环境名。")
            with self.lock:
                if self.busy() or self.stopping:
                    raise RequestError("请等待其他操作完成。", 409)
                self.checking = True
            try:
                _, options, _, _ = hosts.access(Path.home().resolve())
                key = next((k for k in options if hmac.digest(self.route_key, k.encode(), "sha256").hex()
                            == body["listener"]), None)
                if not key:
                    raise hosts.Problem("未找到所选专用监听，请重新读取本机配置。")
                request = dict(name=name, resume=False, external=key)
                plan, _ = local.plan(request)
                if plan.public["action"] != "publish":
                    raise hosts.Problem("请先完成依赖安装。")
                expected = local.measure_external(plan)
                request["expected"] = expected
                plan = plan._replace(expected=expected)
                if local.plan(request)[0] != plan:
                    raise hosts.Problem("本机配置或专用链路已变化，请重新检测。")
                with self.lock:
                    ticket = self.issue("local", request, plan)
                return {**plan.public, "ticket": ticket, "egress_ip": str(expected)}
            finally:
                with self.lock:
                    self.checking = False
        if path == "/api/local/policy":
            fields(body, ())
            return {"rules": local.runtime.required_rules()}
        if path == "/api/local/checks":
            fields(body, ("name",), ("name",))
            name = instance(body["name"])
            observation = {}
            with self.host_checks:
                try:
                    items = acceptance.host_report(name, False, observation=observation)
                except hosts.INVALID + (hosts.Problem,):
                    observation = {"problem": "无法确认本机状态，请核对入口、目录权限和代理配置后刷新。"}
                    items = []
                with self.lock:
                    result = self.observe_host(name, observation)
            return {**result, "items": [{"title": i["title"], "state": i["state"]} for i in items]}
        if path == "/api/local/list":
            fields(body, ())
            rows = hosts.inventory()
            for row in rows:
                if row["kind"] == "managed":
                    if row.get("reservation"):
                        try:
                            local.reservation_plan(hosts.envs.managed(Path.home().resolve(), row["name"]))
                            row["canCancel"] = True
                        except hosts.INVALID + (hosts.Problem,):
                            row["canCancel"] = False
            return {"hosts": rows}
        if path == "/api/local/options":
            fields(body, ("resume", "automatic"))
            name = instance(body["resume"]) if "resume" in body else None
            if any(not local.deps.installed(name) for name in local.deps.DOWNLOADS):
                return {"dependencies": True}
            if body.get("automatic") is True:
                return {"subscriptions": self.catalog(None)}
            if name:
                host = hosts.envs.managed(Path.home().resolve(), name)
                host.inspect()
                owner = host.ownership()
                if owner and local.runtime.file_stat(host.config):
                    return {"saved": True}
            groups, _, _ = hosts.group_options()
            if name:
                groups = {key: label for key, label in groups.items()
                          if owner and owner["choice"] == hosts.envs.choice_digest(label)}
                if not groups:
                    raise RequestError("找不到原出口，请切回部署时使用的订阅并重载。", 422)
            return {"groups": [{"value": key, "label": public_text(label)} for key, label in groups.items()]}
        if path == "/api/local/verify":
            fields(body, ("name","confirmed","location"), ("name",))
            name = instance(body["name"])
            host = next((item for item in hosts.envs.discover(Path.home().resolve()) if item.name == name), None)
            if not host:
                raise RequestError("未找到该环境，请刷新。", 404)
            if body.get("confirmed") is not True:
                if host.kind == "ny":
                    raise RequestError("请先确认本次原装环境联网检查。", 409)
                return hosts.inspect(host, hosts.current_handler())
            result = {}
            with self.lock:
                if self.stopping or self.busy():
                    raise RequestError("请等待当前操作完成后再检测出口。", 409)
                self.verifying = True
                revision = self.host_epoch[name]
            try:
                result = acceptance.verify_exit(host, location=body.get("location") is True)
            finally:
                with self.lock:
                    self.verifying = False
                    if result.get("online") is not True:
                        self.invalidate_evidence("host", name, online_only=result.get("online") is False)
                    elif revision != self.host_epoch[name]:
                        raise RequestError(acceptance.DRIFT, 409)
                    result["revision"] = self.host_epoch[name]
            return result
        with self.lock:
            if self.stopping or self.maintaining or self.checking or self.verifying or self.thread and self.thread.is_alive():
                raise RequestError("请等待当前部署结束。", 409)
            self.maintaining = "link"
        try:
            if path == "/api/local/link-preview":
                fields(body, ("name", "restore"), ("name", "restore"))
                if type(body["restore"]) is not bool:
                    raise RequestError("请指定链接操作。")
                host = hosts.envs.managed(Path.home().resolve(), instance(body["name"]))
                plan = hosts.link_preview(host, body["restore"])
                before, after, _ = plan
                with self.lock:
                    ticket = self.issue("link", host, body["restore"], plan)
                return {"ticket": ticket, "before": Path(before[0]).stem if before else "未设置",
                        "after": (Path(after[0]).stem if after else "取消登记") if body["restore"] else host.name}
            fields(body, ("ticket", "confirmed"), ("ticket", "confirmed"))
            with self.lock:
                pending = self.lookup("link", body["ticket"])
                if body["confirmed"] is not True:
                    raise RequestError("链接切换需单独确认，请重新预览。", 409)
                self.discard(body["ticket"])
            hosts.update_link(*pending[2:])
            return {"verified": True}
        finally:
            with self.lock:
                self.maintaining = False

    def local_api(self, path, body):
        if path in ("/api/local/access", "/api/local/connect", "/api/local/policy", "/api/local/checks", "/api/local/list", "/api/local/options", "/api/local/verify",
                    "/api/local/link-preview", "/api/local/link"):
            try:
                return 200, self.host_api(path, body)
            except hosts.Problem as error:
                raise RequestError(str(error), 422) from None
            except hosts.INVALID:
                raise RequestError("请核对环境的完整性、文件权限和系统链接归属后重试。", 422) from None
        if path == "/api/local/status":
            fields(body, ())
            with self.lock:
                job = self.local_job or {}
                result = local.status()
                if job.get("running") and result["state"] != "running":
                    return 200, {"state": "running", "step": "正在执行部署"}
                if job.get("error") and (job["base_status"] != result or
                                         job.get("package") and local.deps.installed(job["package"])):
                    job.pop("error")
                if result.get("record_error"):
                    return 200, result
                if job.get("error") and result["state"] != "running":
                    return 200, {"state": "failed", "step": "读取本机状态", "message": job["error"],
                                 **({"name": job["name"], "early": True} if job.get("name") else {})}
                return 200, result
        if path == "/api/local/run":
            return 202, self.start_local(body)
        if path != "/api/local/preview":
            raise RequestError("页面不存在。", 404)
        return self.prepare_local(local_request(body))

    def prepare_local(self, request):
        try:
            plan, _ = local.plan(request)
        except local.Problem as error:
            raise RequestError(str(error), 422) from None
        except Exception:
            raise RequestError("请检查仓外私有配置、工具、入口归属及权限，再重新检测。", 422) from None
        with self.lock:
            if plan.public["action"] == "reload":
                return 200, plan.public
            ticket = self.issue("local", request, plan)
            return 200, {**plan.public, "ticket": ticket}

    def start_local(self, body):
        fields(body, ("ticket", "maintenance", "package", "confirm_exit"), ("ticket", "maintenance"))
        ticket = value_text(body["ticket"], 128, "请先执行离线预览。")
        if type(body["maintenance"]) is not bool or ("package" in body and not isinstance(body["package"], str)):
            raise RequestError("部署确认无效。")
        with self.lock:
            if self.stopping:
                raise RequestError("控制台正在关闭。", 503)
            if self.local_job and self.local_job["ticket"] == ticket:
                return {}
            if self.maintaining or self.checking or self.verifying or self.thread and self.thread.is_alive():
                raise RequestError("已有任务正在部署，请等待完成。", 409)
            if self.active_controls or any(controller.running() for controller in self.panels.values()):
                raise RequestError("VM 正在操作或检查，请稍后再部署主机。", 409)
            preview = self.lookup("local", ticket)
            _, _, request, plan = preview
            if request.get("external") and body.get("confirm_exit") != str(plan.expected):
                raise RequestError("请确认刚刚实测的专用出口。", 409)
            if body["maintenance"] != plan.public["maintenance"] or body.get("package") != plan.public.get("package"):
                raise RequestError("请单独确认本次依赖下载或共享配置维护。", 409)
            self.discard(ticket)
            if plan.host:
                self.invalidate_evidence("host", plan.host.name)
            self.local_job = {"ticket": ticket, "running": True, "name": plan.host.name if plan.host else None}
            if plan.public.get("action") == "install":
                self.local_job["package"] = plan.public["package"]
            self.thread = threading.Thread(target=self.run_local, args=(request, plan), name="host-deployment")
            try:
                self.thread.start()
            except RuntimeError:
                self.local_job = None
                raise RequestError("无法启动主机部署，请重新预览。", 503) from None
            return {}

    def run_local(self, request, plan):
        message = ""
        try:
            local.run(request, plan)
        except local.Problem as error:
            message = str(error)
        except Exception:
            message = "无法执行主机部署，请检查安装目录权限并重新预览。"
        with self.lock:
            self.local_job.update(running=False, error=message)
            if message:
                self.local_job["base_status"] = local.status()

    def clear_host_error(self, name):
        if self.local_job and self.local_job.get("name") == name:
            self.local_job.pop("error", None)

    def start(self, body):
        fields(body, ("ticket", "maintenance"), ("ticket", "maintenance"))
        ticket = value_text(body["ticket"], 128, "请先执行离线预览。")
        confirmed = body["maintenance"]
        if type(confirmed) is not bool:
            raise RequestError("维护确认无效。")
        with self.lock:
            if self.stopping:
                raise RequestError("控制台正在关闭。", 503)
            if self.job and self.job["ticket"] == ticket:
                return {"env": self.job["env"]}
            if self.maintaining or self.checking or self.verifying or self.thread and self.thread.is_alive():
                raise RequestError("已有任务正在部署。请查看当前任务。", 409)
            preview = self.lookup("vm", ticket)
            _, _, request, plan = preview
            if plan["requires_maintenance"] and not confirmed:
                raise RequestError("请确认预览中的维护影响后再继续。", 409)
            env = request["env"]
            if self.in_use[env] or self.active_controls or any(controller.running() for controller in self.panels.values()):
                raise RequestError("有 VM 正在执行面板操作，请完成后再部署。", 409)
            self.discard(ticket)
            self.check_vm_intent(request)
            self.invalidate_evidence("vm", env)
            self.job = {"env": request["env"], "ticket": ticket, "running": True}
            self.readiness.pop(env, None)
            self.thread = threading.Thread(target=self.run, args=({**request, "maintenance": confirmed}, plan),
                                           name="vm-deployment")
            try:
                self.thread.start()
            except RuntimeError:
                self.job = None
                raise RequestError("无法启动后台部署。请重新预览后重试。", 503) from None
            self.latest_tickets[env] = ticket
            return {"env": request["env"]}

    def run(self, request, plan):
        try:
            raw = self.engine.run(request, expected_plan=plan)
            result = public_record(raw)
            if raw.get("not_started"):
                # Another writer can change the ledger at any time. Its progress
                # cannot acknowledge or supersede this ticket's refusal.
                outcome = {"refusal": result, "refused_create": bool(request.get("create"))}
            elif result["state"] in ("failed", "action_required"):
                current = public_record(self.engine.status(request["env"]))
                outcome = {}
                if result != current:
                    if request.get("create"):
                        outcome = {"refusal": result, "refused_create": True}
                    else:
                        outcome = {"early_result": result, "base_record": current}
            else:
                outcome = {}
        except SetupError as error:
            outcome = {"error": public_text(str(error), "部署中断。请修正后重新预览。")}
        except Exception:
            outcome = {"error": "部署中断。请检查下方步骤，修正后重新预览。"}
        if "error" in outcome and request.get("create"):
            outcome = {"refusal": {"state": "failed", "steps": [], "error": outcome["error"]},
                       "refused_create": True}
        elif "error" in outcome:
            try:
                outcome["base_record"] = public_record(self.engine.status(request["env"]))
            except Exception:
                # A repaired ledger supersedes an attempt we could not read.
                outcome["base_record"] = None
        if outcome and request.get("rebind"):
            outcome["rebind"] = True
        with self.lock:
            self.job.update(outcome, running=False)
            # A later deployment in another VM must not erase a failure before the first disk write.
            if outcome:
                self.early_jobs[request["env"]] = outcome
            else:
                self.early_jobs.pop(request["env"], None)

    def readiness_stamp(self, env, target):
        controller = self.panels.get((env, target))
        if not target or (controller and controller.running()):
            return None
        try:
            directory = target.directory.stat()
            files = tuple(local.stamp(target.directory / key) for key in
                          ("env.sh", "ctl.sh", "status-panel.py", "open-claude-browser.sh",
                           "proxy-tunnel.sh", "asvm-limactl"))
            epoch = panel.readiness_epoch(target.directory / ".vm-lifecycle.lock")
        except (OSError, ValueError):
            return None
        return target, directory.st_dev, directory.st_ino, files, epoch

    def observe_panel(self, env, path, code, data):
        if path != "/api/status":
            egress = path in ("/api/egress", "/api/egress/auto")
            if code == 200 and (data.get("status") if egress else data["webrtc"]["state"]) == "fail":
                with self.lock:
                    if egress:
                        self.readiness[env] = None
                    self.invalidate_evidence("vm", env, online_only=not egress)
            return
        checks = data.get("checks")
        if not isinstance(checks, dict):
            checks = {}
        # Legacy collectors may omit claude_binary. Honor it when supplied.
        required = (*guest.REQUIRED_STATUS, "clash_connections")
        if "claude_binary" in checks:
            required += ("claude_binary",)
        running = (guest.status_state(checks, "vm") == "pass" and checks["vm"].get("value") == "Running")
        valid = (code == 200 and data.get("environment") == env and not data.get("stale")
                 and not data.get("external_lock") and (data.get("operation") or {}).get("state") != "running"
                 and all(isinstance(v, dict) for v in checks.values()))
        observed = acceptance.vm_observation(checks) if valid else None
        def changed(snapshot):
            return observed is None or acceptance.changed(snapshot[2:], observed)
        with self.lock:
            if self.pending_online and self.pending_online[:2] == ("vm", env) and changed(self.pending_online[2]):
                self.pending_online = None
            for ticket, item in list(self.tickets.items()):
                if item[0] == "accept" and item[2][:2] == ("vm", env):
                    if changed(item[5]):
                        self.discard(ticket, "对应环境已变化")
            if valid and running and all(guest.status_state(checks, key) == "pass" for key in required):
                return
            cached = self.readiness.get(env)
            if not running or (cached and cached[1] in ("ready", "unverified")):
                # Replacing the pending tuple also rejects a late successful ready response.
                self.readiness[env] = None

    def cached_readiness(self, env, targets, *, vm=None):
        with self.lock:
            cached = self.readiness.get(env)
            if not cached:
                # Old deployment records have no epoch, file identity or expiry.
                return {"readiness": "unverified"}
            if cached[1] == "unverified":
                return {"readiness": "unverified"}
        target = (targets if targets is not None else instances.discover()[0]).get(env)
        if target and vm is None:
            vm = target.vm_state()
        with self.lock:
            if self.readiness.get(env) is not cached:
                return {"readiness": "unverified"}
            if vm != "Running" or cached[0] != self.readiness_stamp(env, target):
                self.readiness[env] = None
                return {"readiness": "unverified"}
            expired = time.monotonic() >= cached[2]
            return {"readiness": "unverified" if expired else cached[1],
                    "checked_at": cached[3], "expired": expired}

    def status(self, env, targets=None, *, resolve=True, attempt=False, ticket=None):
        with self.lock:
            job = dict(self.job) if self.job else {}
            # A fresh visit by name reads the instance. Only the originating
            # progress page (or the legacy current-job query) follows a refusal.
            follow_ticket = ticket is not None or not env
            env = env or job.get("env")
            if ticket is not None and self.latest_tickets.get(env) != ticket:
                return {"env": env, "state": "action_required", "steps": [], "retry": "home",
                        "error": "本次部署进度已失效，请返回 VM 环境核对最新记录。",
                        "deployed": False, "readiness": "unverified", "login": "unverified"}
            active_job = self.job
            attempt_record = self.early_jobs.get(env)
            if env != job.get("env"):
                job = attempt_record or {}
        if not env:
            return {"env": "", "state": "idle", "steps": []}
        try:
            with ExitStack() as lease:
                if resolve:
                    deployment_lock(env, lease)
                record = public_record(self.engine.status(env))
        except (SetupError, ControlUnavailable) as error:
            blocked = isinstance(error, ControlUnavailable)
            return {"env": env, "state": "running" if job.get("running") else "action_required",
                    "steps": [], "error": str(error) if blocked else
                    "部署记录无法读取。请核对 status.json 归属、权限（0600）与格式，损坏时从可信备份恢复。",
                    "control_blocked": blocked,
                    "deployed": bool(targets and env in targets), "record_error": True,
                    "readiness": "unverified", "login": "unverified"}
        except Exception:
            raise RequestError("当前无法读取部署进度。请稍后重新查询。", 503) from None
        if attempt and follow_ticket and job.get("refusal"):
            refusal = job["refusal"]
            detail = refusal.get("error") or next(
                (step["message"] for step in refusal["steps"] if step["state"] == refusal["state"]),
                "本次部署未启动，请稍后重新预览。")
            deployed = record["state"] == "complete"
            retry = "create" if job.get("refused_create") and record["state"] == "idle" else "home"
            if job.get("rebind") and deployed:
                retry = "rebind"
            return {"env": env, "state": refusal["state"], "steps": refusal["steps"], "error": detail,
                    "retry": retry,
                    "deployed": deployed, "readiness": "unverified", "login": "unverified",
                    **({"rebind_error": detail} if deployed and job.get("rebind") else {})}
        if "base_record" in job and record != job["base_record"]:
            with self.lock:
                # Only expire this attempt, never a newer run started during the read.
                if self.early_jobs.get(env) is attempt_record:
                    self.early_jobs.pop(env, None)
                if self.job is active_job and active_job and active_job["env"] == env:
                    for key in ("error", "early_result", "base_record", "rebind"):
                        active_job.pop(key, None)
            job = {}
        early = job.get("early_result")
        rebind_error = ""
        # Keep the installed VM usable. Only the progress view follows the failed attempt.
        if job.get("rebind") and record["state"] == "complete" and (early or job.get("error")):
            detail = job.get("error") or next((step["message"] for step in early["steps"]
                                               if step["state"] == early["state"]), "")
            rebind_error = "重新选择首跳未完成，原 VM 已保留。" + detail
            if attempt:
                record = early or {"state":"failed", "steps":[]}
            job = {}
        elif early:
            record = early
        state = record["state"]
        if job.get("running"):
            state = "running"
        elif job.get("error") and state != "running":
            state = "failed"
        deployed = bool(rebind_error) or state == "complete" or (state == "action_required" and record["deployed"])
        readiness = {"readiness": "unverified"}
        if state != "running":
            readiness = self.cached_readiness(env, targets) if resolve else {"readiness": record.get("readiness")}
        login = record.get("login")
        return {
            "env": env, "state": state, "steps": record["steps"], "error": job.get("error", ""), "deployed": deployed,
            **({"rebind_error": rebind_error} if rebind_error else {}),
            **({key: record[key] for key in ("deployed_version", "verified_at") if key in record}
               if state == "complete" else {}),
            **readiness,
            "login": login if login in ("ready", "pending", "unverified") else "unverified",
        }

    def list_instances(self):
        targets, names = instances.discover()
        with self.lock:
            names.update(self.early_jobs)
            if self.job:
                names.add(self.job["env"])
        result = []
        for env in sorted(names | targets.keys()):
            try:
                status = self.status(env, targets)
            except RequestError:
                status = {"state": "action_required", "record_error": True, "readiness": "unverified", "login": "unverified"}
            target = targets.get(env)
            managed = maintenance.managed(env)
            if not target and not managed and status["state"] in ("idle", "complete"):
                continue
            deployed = bool(target and status["state"] != "running")
            result.append({"env": env, "state": status["state"], "deployed": deployed,
                           "readiness": status["readiness"], "login": status["login"],
                           **{k: status[k] for k in ("record_error", "control_blocked", "checked_at", "expired",
                                                     "deployed_version", "verified_at", "rebind_error") if k in status},
                           **({"error": status["error"]} if status.get("record_error") and status.get("error") else {}),
                           **({"managed": True} if managed else {})})
        return {"instances": result}

    def control(self, path, env, lease, prior=None):
        with self.lock:
            if self.stopping:
                raise RequestError("控制台正在关闭。", 503)
            passive = path in ("/api/panel/summary", "/api/panel/operation", "/api/panel/status")
            if not passive and self.local_job and self.local_job["running"]:
                raise RequestError("host_deployment_in_progress", 409)
            if not passive and self.job and self.job.get("running") and self.job["env"] != env:
                raise RequestError("另一台 VM 正在部署，完成后再操作当前环境。", 409)
            if self.maintaining and not (self.maintaining in ("project", "terminal", "checkup", "link") and passive or
                                         self.maintaining == "terminal" and path == "/api/accept/current"):
                raise RequestError("正在执行维护，请稍后操作。", 409)
            targets, _ = instances.discover()
            target = targets.get(env)
            if not target:
                raise RequestError("未找到此实例已部署的状态面板。", 409)
            # Hold the installer's shared lock through the request or the asynchronous lifecycle waiter.
            ledger, idle = deployment_lock(env, lease)
            status = self.status(env, targets, resolve=False)
            if idle and status.get("record_error") and path == "/api/panel/vm/stop" and ledger is not None:
                if not os.path.lexists(ledger / "run.lock"):
                    _, idle = deployment_lock(env, lease, create=True)
            if status.get("record_error") and path not in ("/api/panel/summary", "/api/panel/vm/stop",
                                                            "/api/panel/operation", "/api/panel/status"):
                raise RequestError("部署记录无法读取，仅支持查看状态和停机。请先恢复原部署记录。", 409)
            if not idle or status["state"] == "running":
                raise RequestError("请等待该实例部署完成。", 409)
            key = (env, target)
            if key not in self.panels:
                self.panels[key] = panel.create_panel(
                    target.directory, writable=True, host_files=target.directory, environment=env,
                    observe=lambda path, code, data: self.observe_panel(env, path, code, data))
            controller = self.panels[key]
            if path in ("/api/panel/vm/start", "/api/panel/vm/stop"):
                self.readiness[env] = None
                self.invalidate_evidence("vm", env)
            self.in_use[env] += 1
            if not passive:
                self.active_controls += 1
        try:
            if path in ("/api/accept/read", "/api/accept/test", "/api/accept/current"):
                return 200, acceptance.vm_report(env, target, controller, path == "/api/accept/test", prior)
            controls_current = True
            if path in ("/api/ready", "/api/panel/status") and maintenance.managed(env):
                ctl = target.directory / "ctl.sh"
                try:
                    controls_current = (instances.trusted(ctl, private=True, executable=True)
                                        and ctl.read_bytes() == (guest.ROOT / "host/ctl.sh").read_bytes())
                except OSError:
                    controls_current = False
                if not controls_current:
                    with self.lock:
                        self.readiness[env] = None
                    if path == "/api/ready":
                        raise RequestError("请停止 VM，在「维护」中更新控制脚本后核验 Claude Code 2.1.332。", 409)
            if path == "/api/ready":
                return 200, self.ready(env, target)
            if path == "/api/panel/summary":
                vm = target.vm_state()
                state = controller.operation()
                busy = state["external_lock"] or (state["operation"] or {}).get("state") == "running"
                readiness = self.cached_readiness(env, targets,
                                       vm="unknown" if busy or status.get("record_error") else vm)
                return 200, {"vm": vm, "operation": state["operation"], "external_lock": state["external_lock"],
                             **readiness}
            code, data = controller.dispatch("/api/" + path.removeprefix("/api/panel/"), authorized=True, lease=lease)
            if path == "/api/panel/status" and not controls_current and code == 200:
                data["checks"]["claude_binary"] = {"status": "unknown", "outdated": True}
            if path == "/api/panel/status" and status.get("record_error"):
                data["record_error"] = True
                if code == 200:
                    data["panel"]["auto_egress"] = False
            return code, data
        finally:
            with self.lock:
                self.in_use[env] -= 1
                if not passive:
                    self.active_controls -= 1

    def ready(self, env, target):
        with self.lock:
            stamp = self.readiness_stamp(env, target)
            if stamp is None:
                return {"readiness": "unverified"}
            # A stop or another verification can supersede this request while ctl runs.
            pending = self.readiness[env] = (stamp, "unverified")
        ctl = str(target.directory / "ctl.sh")
        try:
            result = subprocess.run([ctl, "ready", "--json"], stdin=subprocess.DEVNULL,
                                    stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=105)
            record = load_json(result.stdout)
            if result.returncode not in (0, 1) or record.get("schema_version") != 1 or type(record.get("ready")) is not bool:
                raise ValueError
            readiness = guest.readiness_result(record, result.returncode)
        except (OSError, ValueError, AttributeError, subprocess.SubprocessError):
            raise RequestError("暂时无法核验环境就绪状态。请在实例状态面板查看服务状态。", 503) from None
        vm = target.vm_state()
        with self.lock:
            current = instances.discover()[0].get(env)
            if (self.readiness.get(env) is not pending or stamp != self.readiness_stamp(env, current)
                    or vm != "Running"):
                return {"readiness": "unverified"}
            egress = record.get("egress")
            if (isinstance(egress, dict) and egress.get("checked") is True
                    and egress.get("expected_matched") is False and egress.get("status") == "fail"
                    and egress.get("reason") == "egress_mismatch"):
                self.invalidate_evidence("vm", env, online_only=True)
            checked_at = panel.now()
            self.readiness[env] = (stamp, readiness, time.monotonic() + READINESS_TTL, checked_at)
        return {"readiness": readiness, "checked_at": checked_at}

    def busy(self):
        return (self.maintaining or self.checking or self.verifying or bool(self.thread and self.thread.is_alive()) or self.active_controls > 0
                or any(controller.running() for controller in self.panels.values()))

    def terminal(self, body):
        keys = ("kind", "name", "confirmed")
        fields(body, keys, keys)
        kind, name = body["kind"], instance(body["name"])
        if kind not in ("vm", "host") or body["confirmed"] is not True:
            raise RequestError("请明确选择要启动的环境。")
        with self.lock:
            if self.stopping or self.busy() or time.monotonic() < self.next_terminal:
                raise RequestError("正在处理其他操作，请稍后再试。", 409)
            self.maintaining = "terminal"
        try:
            try:
                argv = terminal_command(kind, name)
            except hosts.INVALID + (SetupError, hosts.Problem, release.Error):
                raise RequestError("无法确认启动入口，请刷新状态并检查环境。", 409) from None
            # The macOS permission prompt must not hold file locks or the server mutex.
            open_terminal(argv)
            return {"opened": True}
        finally:
            with self.lock:
                self.next_terminal = time.monotonic() + 1
                self.maintaining = False

    def maintain(self, path, body):
        if path == "/api/maintenance/files":
            return maintenance.host_files(instance(body["name"]))
        if path == "/api/maintenance/preview":
            fields(body, ("kind", "name", "remove"), ("kind", "name", "remove"))
            kind, remove = body["kind"], body["remove"]
            if (kind not in ("project", "host", "vm", "reservation") or type(remove) is not bool
                    or kind == "reservation" and not remove):
                raise RequestError("维护操作无效。")
            name = instance(body["name"]) if kind != "project" else ""
            if kind == "project" and (body["name"] != "" or remove):
                raise RequestError("项目操作无效。")
            with self.lock:
                if self.stopping or self.busy():
                    raise RequestError("请等待部署和实例操作结束。", 409)
            plan = maintenance.preview(kind, name, remove)
            with self.lock:
                if self.stopping or self.busy():
                    raise RequestError("实例正在使用，请重新检查。", 409)
                ticket = self.issue("maintenance", kind, name, remove, plan)
            result = {"ticket": ticket, "changes": plan[0]}
            if kind == "host":
                result["preserve"] = ["保留原名和端口占用、共享监听及环境配置。",
                                      "保留账号、Chrome 资料、工作目录、CLI、旧版、安装包和备份。",
                                      "保留部署记录，未完成的部署仍需继续核验。"]
            return result
        fields(body, ("ticket", "confirmed"), ("ticket", "confirmed"))
        with self.lock:
            pending = self.lookup("maintenance", body["ticket"])
            if self.stopping or self.busy() or body["confirmed"] is not True:
                raise RequestError("请等待其他任务结束并确认维护。", 409)
            if pending[2] == "vm" and self.in_use[pending[3]]:
                raise RequestError("正在读取此 VM 的状态，请稍后重试。", 409)
            self.maintaining = pending[2]
            self.discard(body["ticket"])
            kind, name = pending[2:4]
            self.invalidate_evidence("host" if kind == "reservation" else kind, name)
        try:
            maintenance.apply(*pending[2:])
            with self.lock:
                if kind in ("host", "reservation"):
                    self.clear_host_error(name)
                if kind == "project":
                    self.stopping = True
                    self.tickets.clear()
                if kind == "vm":
                    self.readiness[name] = None
                    for key in list(self.panels):
                        if key[0] == name:
                            self.panels.pop(key).shutdown()
            return {"done": True}
        finally:
            with self.lock:
                self.maintaining = False

    def scan(self):
        data = checkup.scan(self.terminal_flags)
        with self.lock:
            ticket = self.issue("scan", data)
        return {**data[0], "scan": ticket}

    def cleanup(self, path, body):
        with self.lock:
            if self.stopping or self.busy():
                raise RequestError("请等待部署和实例操作结束。", 409)
            self.maintaining = "checkup"
        try:
            if path == "/api/checkup/scan":
                fields(body, ())
                return self.scan()
            if path == "/api/checkup/preview":
                keys = ("scan", "action", "name", "selected", "backup")
                fields(body, keys, keys)
                with self.lock:
                    scan = self.lookup("scan", body["scan"])
                name = instance(body["name"]) if body["name"] != "" else ""
                selected = body["selected"]
                if (not isinstance(selected, list) or any(not isinstance(k, str) for k in selected)
                        or not isinstance(body["backup"], str)):
                    raise RequestError("请重新选择处理项目。")
                args = body["action"], name, selected, body["backup"]
                plan = checkup.plan(scan[2], *args)
                with self.lock:
                    ticket = self.issue("cleanup", scan[2], args, plan, ttl=180)
                return {"ticket":ticket, "name":plan[0], "changes":[checkup.LABELS[k] for k in plan[1]]}
            fields(body, ("ticket", "confirmed"), ("ticket", "confirmed"))
            with self.lock:
                pending = self.lookup("cleanup", body["ticket"])
                if body["confirmed"] is not True:
                    raise RequestError(checkup.DRIFT, 409)
                self.discard(body["ticket"])
                # Restore requests carry only a backup id. The verified plan resolves its owner.
                target = pending[4][0]
                if target:
                    self.invalidate_evidence("host", target)
            checkup.apply(*pending[2:])
            if target:
                with self.lock:
                    self.clear_host_error(target)
            return self.scan()
        finally:
            with self.lock:
                self.maintaining = False

    def accept(self, path, body):
        if path == "/api/accept/guide":
            fields(body, ("ticket",), ("ticket",))
            with self.lock:
                if not self.ny_guide or self.ny_guide[0] != body["ticket"]:
                    raise RequestError("本次采样尚未开始或已结束。", 409)
                return {"guide":self.ny_guide[1]}
        online = path == "/api/accept/test"
        verify = path == "/api/accept/current"
        keys = ("kind","name","phase") + (("ticket","confirmed") if online else ("ticket",) if verify else ())
        fields(body, keys, keys)
        kind, name, phase = body["kind"], instance(body["name"]), body["phase"]
        if kind not in ("host","vm") or phase not in ("before","after"):
            raise RequestError("请选择验收环境与阶段。")
        subject = (kind, name, phase)
        snapshot = None

        def check_access():
            blocked = self.maintaining and not (verify and self.maintaining == "terminal")
            if self.stopping or blocked or (not verify and (self.checking or self.thread and self.thread.is_alive())):
                raise RequestError("请等待部署或检查完成。", 409)

        if online or verify:
            with self.lock:
                check_access()
                prior = self.lookup("accept", body["ticket"])
                if subject != prior[2]:
                    raise RequestError("验收对象或阶段不匹配。", 409)
                if online and (body["confirmed"] is not True or prior[4] or prior[3] is None):
                    raise RequestError("请先检查环境并单独确认联网。", 409)
                if kind == "host":
                    epoch = self.host_epoch[name]
                    pending = self.pending_online
            # Reading the browser, network or VM state can involve slow system calls.
            # Revalidate the lease before acting on either success or failure.
            unavailable = False
            try:
                current = acceptance.context(kind, name)
            except hosts.INVALID + (hosts.Problem,):
                if kind != "host":
                    raise
                unavailable = True
        with self.lock:
            check_access()
            if online or verify:
                if self.lookup("accept", body["ticket"]) is not prior:
                    raise RequestError(acceptance.DRIFT, 409)
                if kind == "host":
                    # An obsolete read must not invalidate a newer browser observation.
                    active = self.pending_online
                    if epoch != self.host_epoch[name] or (active is not pending and
                            any(p and p[:2] == subject[:2] for p in (pending, active))):
                        self.discard(body["ticket"], "对应环境已变化")
                        raise RequestError(acceptance.DRIFT, 409)
                    if unavailable:
                        self.invalidate_evidence(kind, name)
                        raise RequestError(acceptance.DRIFT, 409, changed=True)
                if current != prior[3]:
                    if kind == "host":
                        self.revoke_host_drift(name, current)
                        self.host_epoch[name] += 1
                    else:
                        self.discard(body["ticket"], "对应环境已变化")
                    raise RequestError(acceptance.DRIFT, 409, changed=kind == "host")
                snapshot = prior[5]
            if not verify:
                self.checking = True
                if online:
                    self.discard(body["ticket"])
                    if kind == "host":
                        self.invalidate_evidence(kind, name, online_only=True)
                    self.pending_online = (kind, name, prior[3] if kind == "host" else snapshot, threading.current_thread())
                if kind == "host":
                    revision = self.host_epoch[name]
                if online and kind == "host" and name == "ny":
                    self.ny_guide = (body["ticket"], "")
        if verify:
            if kind == "vm":
                try:
                    with ExitStack() as lease:
                        self.control(path, name, lease, snapshot)
                except Exception:
                    with self.lock:
                        self.discard(body["ticket"], "对应环境已变化")
                    raise
            with self.lock:
                check_access()
                self.lookup("accept", body["ticket"])
            return {"current":True}
        try:
            if kind == "host":
                def guide(url):
                    with self.lock:
                        self.ny_guide = (body["ticket"], url)
                with ExitStack() as locks:
                    if online and name != "ny":
                        locks.enter_context(checkup.exclusive())
                    before = acceptance.context(kind, name)
                    if online and before != prior[3]:
                        raise hosts.Problem(acceptance.DRIFT)
                    sampled = []
                    observation = None if online else {}
                    items = acceptance.host_report(name, online, guide if self.ny_guide else None, sampled,
                                                   observation=observation)
            else:
                with ExitStack() as lease:
                    _, (items, snapshot) = self.control(path, name, lease, snapshot)
            context = acceptance.context(kind, name)
            # Browser sampling may change Chrome, never the host network or route.
            if kind == "host":
                if (before or ())[:2] != (context or ())[:2]:
                    raise hosts.Problem(acceptance.DRIFT)
                if not online and (before != context or observation.get("context", context) != context):
                    raise hosts.Problem(acceptance.DRIFT)
                if online and (not context or (before[-1] and before[-1] != context[-1])
                               or (sampled and sampled[0] != context[-1])):
                    raise hosts.Problem(acceptance.DRIFT)
            with self.lock:
                if ((online and self.pending_online is None) or
                        (not online and kind == "host" and revision != self.host_epoch[name])):
                    raise RequestError(acceptance.DRIFT, 409)
                if online and kind == "host":
                    root = self.pending_online[2][-1]
                    if root and root != context[-1]:
                        raise hosts.Problem(acceptance.DRIFT)
                changed = False
                if kind == "host" and not online:
                    observation["context"] = context
                    changed = self.observe_host(name, observation)["changed"]
                ticket = self.issue("accept", subject, context, online, snapshot, ttl=180)
            return {"items":items, "ticket":ticket, **({"changed":True} if changed else {}),
                    **({"can_measure": observation.get("can_measure") is True} if kind == "host" and not online else {})}
        except hosts.INVALID + (hosts.Problem,) as error:
            if kind != "host":
                raise
            with self.lock:
                self.invalidate_evidence(kind, name)
            message = str(error) if isinstance(error, hosts.Problem) else checkup.UNSAFE
            raise RequestError(message, 409, changed=True) from None
        finally:
            with self.lock:
                self.ny_guide = None
                self.pending_online = None
                self.checking = False

    def dispatch(self, path, body):
        with self.lock:
            if self.stopping:
                raise RequestError("请重新运行 asvm 打开新版控制台。", 503)
            self.last_activity = time.monotonic()
            if (self.maintaining or self.checking) and path in ("/api/local/run","/api/run","/api/local/link","/api/local/verify"):
                raise RequestError("请等待验收结束。", 409)
        if path in ("/api/checkup/scan","/api/checkup/preview","/api/checkup/apply",
                    "/api/accept/read","/api/accept/test","/api/accept/current","/api/accept/guide"):
            try:
                if path.startswith("/api/checkup/"):
                    return 200, self.cleanup(path, body)
                if path == "/api/accept/read" and isinstance(body, dict) and body.get("kind") == "host":
                    # Order offline reads with detail observations, never with browser sampling.
                    with self.host_checks:
                        return 200, self.accept(path, body)
                return 200, self.accept(path, body)
            except hosts.Problem as error:
                raise RequestError(str(error), 409) from None
            except hosts.INVALID + (release.Error,):
                raise RequestError(checkup.UNSAFE, 409) from None
        if path == "/api/terminal":
            return 200, self.terminal(body)
        if path == "/api/version":
            fields(body, ())
            return 200, {"version": maintenance.version()}
        if path in ("/api/maintenance/files", "/api/maintenance/preview", "/api/maintenance/apply"):
            if path == "/api/maintenance/files":
                fields(body, ("name",), ("name",))
            try:
                return 200, self.maintain(path, body)
            except RequestError:
                raise
            except (hosts.Problem, release.Error, local.install.AppMismatch) as error:
                raise RequestError(str(error), 409) from None
            except Exception:
                raise RequestError("无法确认安装归属或维护条件，请检查工具、目录权限和服务状态，再重新预览。", 409) from None
        if path in ("/api/measure", "/api/local/measure", "/api/prepare", "/api/local/prepare"):
            return 200, self.auto_prepare(body, path.startswith("/api/local/"), measure_only=path.endswith("/measure"))
        if path.startswith("/api/local/") and path != "/api/local/cancel":
            return self.local_api(path, body)
        if path == "/api/clients":
            fields(body, ())
            try:
                return 200, {"clients": [{"value": key, "label": panel.CLIENTS[key][0]}
                                         for key in panel.running_clients()]}
            except panel.CLIENT_ERRORS:
                raise RequestError("无法检测运行中的代理客户端。", 422) from None
        if path == "/api/clients/nodes":
            with self.lock:
                if self.busy() or self.stopping:
                    raise RequestError("请等待其他操作完成。", 409)
                self.checking = True
            try:
                return 200, self.client_nodes(body)
            finally:
                with self.lock:
                    self.checking = False
        if path == "/api/catalog":
            fields(body, ("subscription_file",))
            source = absolute_path(body["subscription_file"]) if "subscription_file" in body else None
            subscriptions = self.catalog(source)
            return 200, {"subscriptions": subscriptions}
        if path in ("/api/preview/cancel", "/api/local/cancel"):
            fields(body, ("ticket",), ("ticket",))
            ticket = value_text(body["ticket"], 128, "预览无效。")
            with self.lock:
                expected = "vm" if path == "/api/preview/cancel" else "local"
                if self.tickets.get(ticket, (None,))[0] == expected:
                    self.discard(ticket, "已取消")
            return 200, {"done": True}
        if path == "/api/preview":
            return 200, self.prepare(deployment_request(body))
        if path == "/api/run":
            return 202, self.start(body)
        if path == "/api/status":
            fields(body, ("env", "ticket"), ("env",) if "ticket" in body else ())
            ticket = value_text(body["ticket"], 128, "部署票据无效。") if "ticket" in body else None
            return 200, self.status(instance(body["env"]) if "env" in body else None, attempt=True, ticket=ticket)
        if path == "/api/instances":
            fields(body, ())
            return 200, self.list_instances()
        if path == "/api/ready" or path.startswith("/api/panel/"):
            fields(body, ("env",), ("env",))
            with ExitStack() as lease:
                return self.control(path, instance(body["env"]), lease)
        raise RequestError("页面不存在。", 404)


class Handler(BaseHTTPRequestHandler):
    def setup(self):
        self.request.settimeout(5)
        super().setup()

    def log_message(self, *_args):
        pass

    def send_payload(self, code, mime, content, *, policy=None):
        self.send_response(code)
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(len(content)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Cross-Origin-Resource-Policy", "same-origin")
        self.send_header("Cross-Origin-Opener-Policy", "same-origin")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Content-Security-Policy", policy or panel.content_security_policy(self.server.nonce))
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(content)

    def send_json(self, code, data):
        self.send_payload(code, "application/json; charset=utf-8", json.dumps(data).encode())

    def send_error(self, code, message=None, explain=None):
        self.send_json(code, {"error": "无法处理该请求。"})

    def is_local(self, origins):
        return (self.headers.get_all("Host") == [self.server.host]
                and self.headers.get_all("Origin") in origins
                and self.headers.get_all("Sec-Fetch-Site") in (None, ["none"], ["same-origin"]))

    def matches_header(self, name, expected):
        values = self.headers.get_all(name) or []
        return len(values) == 1 and secrets.compare_digest(values[0].encode("latin-1"), expected.encode())

    def do_GET(self):
        if not self.is_local((None, [self.server.origin])):
            self.send_json(403, {"error": "本机页面校验未通过。"})
            return
        if self.path == "/simulation":
            nonce = secrets.token_urlsafe(24)
            page = panel.render_page(nonce, "simulation").replace(
                f'<meta name="control-token" content="{nonce}">'.encode(), b"")
            policy = ("sandbox allow-scripts; default-src 'none'; connect-src 'none'; "
                      f"script-src 'nonce-{nonce}'; style-src 'nonce-{nonce}'; "
                      "img-src data:; frame-ancestors 'none'; base-uri 'none'; form-action 'none'")
            self.send_payload(200, "text/html; charset=utf-8", page, policy=policy)
            return
        if self.path != "/":
            self.send_error(404)
            return
        self.send_payload(200, "text/html; charset=utf-8", self.server.page)

    def do_POST(self):
        if (not self.is_local(([self.server.origin],))
                or not self.matches_header("X-Panel-Nonce", self.server.nonce)
                or not self.matches_header("X-Panel-Write-Token", self.server.write_token)):
            self.send_json(403, {"error": "本机页面校验未通过。请使用部署命令提供的启动链接。"})
            return
        try:
            lengths = self.headers.get_all("Content-Length") or []
            if (len(lengths) != 1 or not re.fullmatch(r"[0-9]{1,10}", lengths[0])
                    or self.headers.get_all("Transfer-Encoding") is not None
                    or self.headers.get_all("Content-Type") != ["application/json"]):
                raise RequestError("请求必须包含限长的 JSON 内容。")
            length = int(lengths[0])
            if length > MAX_BODY:
                raise RequestError("请求内容过长。", 413)
            raw = self.rfile.read(length)
            if len(raw) != length:
                raise RequestError("请求内容不完整。")
            body = load_json(raw.decode("utf-8"))
            code, data = self.server.dispatch(self.path, body)
        except RequestError as error:
            code, data = error.status, {"error": str(error)}
            if error.changed:
                data["changed"] = True
            if isinstance(error, ControlUnavailable):
                data["control_blocked"] = True
        except (TimeoutError, socket.timeout, UnicodeError, RecursionError, ValueError):
            code, data = 400, {"error": "请求 JSON 无效。"}
        except Exception:
            code, data = 503, {"error": "控制台暂时无法完成请求。"}
        self.send_json(code, data)


def main():
    parser = argparse.ArgumentParser(description="打开主机隔离与 VM 管理控制台。")
    parser.add_argument("--no-open", action="store_true", help="输出本机控制链接，由你手动打开")
    args = parser.parse_args()
    stopping = threading.Event()
    signal.signal(signal.SIGTERM, lambda *_: stopping.set())
    signal.signal(signal.SIGINT, lambda *_: stopping.set())
    with Server(engine) as server:
        server.terminal_flags = checkup.categories(os.environ)
        listener = threading.Thread(target=server.serve_forever, daemon=True)
        listener.start()
        print(server.launch_url if args.no_open else server.origin, flush=True)
        if not args.no_open:
            try:
                subprocess.run(["/usr/bin/open", server.launch_url], stdin=subprocess.DEVNULL,
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False)
            except OSError:
                pass
        stopping.wait()
        with server.lock:
            server.stopping = True
            thread = server.thread
        server.shutdown()
        listener.join()
    if thread is not None:
        thread.join()


if __name__ == "__main__":
    main()
