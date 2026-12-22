"""Non-interactive host deployment. Only fixed messages and flags leave the installer."""
from ipaddress import IPv4Address
from hashlib import sha256
import json
import os
from pathlib import Path
from typing import NamedTuple, Optional

from native import dependencies as deps, environments as envs, install, network_setup as clash, runtime

from . import SetupError, engine, hosts, network as routes, network_catalog as catalog, network_probe


Problem = hosts.Problem


STEPS = {
    "check": "复核订阅、配置和入口",
    "dependencies": "准备应用与命令行工具",
    "listener": "检查专用监听",
    "exit": "验证公网出口",
    "command": "发布命令入口",
    "app": "登记应用入口",
}
PHASES = {
    "install": ("check", "dependencies"),
    "listener": ("check", "dependencies", "listener", "reload"),
    "reserve": ("check", "dependencies", "listener"),
    "publish": ("check", "dependencies", "listener", "exit", "review", "command", "app"),
}
MESSAGES = {
    "check": "预览或本机环境已变化，请重新发起部署。",
    "dependencies": "依赖准备未完成，请检查下载、安装位置和系统授权后继续部署。",
    "listener": "监听更新未完成，请核对配置、权限和本机备份，确认没有其他写入后继续部署。",
    "exit": "监听或出口验证失败。请核对 Clash 运行状态及预期出口，不会自动换组。",
    "command": "命令发布未完成，请核对配置与入口归属后继续部署。",
    "app": "命令已发布，应用登记未完成。请核对应用权限后继续部署。",
    "interrupted": engine.INTERRUPTED,
    "browser": "请完全退出该环境的专用 Chrome，再继续部署。不会关闭其他窗口。",
    "quit": "请在维护时间完全退出 Clash Verge，然后继续部署。",
    "manual": "已为此环境预留端口。请手动配置专用双跳、监听和防直连规则，在 Clash Verge 重载后继续。",
    "reload": "已备份并写入。请在 Clash Verge 重新加载当前订阅后继续部署。",
    "reopen": "已备份并写入。请重新打开 Clash Verge 后继续部署。",
    "installed": "命令行工具已安装，请继续部署。",
    "done": "专用出口已验证，命令和应用入口已部署。",
    **{name: f"请在安装窗口将 {name} 拖入应用程序，完成后继续部署。" for name in deps.APP_EXECUTABLES},
}


class InstallOnly(NamedTuple):
    public: dict
    host: None = None


class Plan(NamedTuple):
    public: dict
    port: int
    expected: Optional[IPv4Address]
    tools: Optional[dict]
    subscription: bytes
    stamps: tuple
    network_digest: str
    host: envs.Host
    group: str
    identity: tuple
    external: Optional[str]


def paths():
    home = Path.home().resolve()
    return home, install.private_dir(home / "DevTools/state/claude-env-kit", home)


def stamp(path):
    info = runtime.file_stat(path)
    return (info.st_dev, info.st_ino, info.st_mtime_ns, info.st_ctime_ns, info.st_mode, info.st_size) if info else None


def reservation_snapshot(home, port):
    root = clash.clash_root(home / runtime.CLASH_DIR)
    info = catalog.helper("host-options", b"", root)
    data, digest = hosts.effective(home)
    if port in hosts.claimed_ports(info["candidate"]) or port in hosts.claimed_ports(data):
        raise Problem("端口已出现在本机配置中，请保留预留记录。")
    files = [root / "profiles", root / "clash-verge.yaml", root / "profiles.yaml"]
    for path in (root / "profiles").iterdir():
        if len(files) > 4096 or not runtime.own_path(path, False):
            raise Problem("无法确认预留后是否修改过配置，请保留记录。")
        files.append(path)
    return sha256(repr((info["snapshots"], digest, [(p.name, stamp(p)) for p in sorted(files)])).encode()).hexdigest()


def untouched_reservation(host, owner):
    home, state = paths()
    try:
        ledger = install.private_dir(state / "web" / host.name, home)
        return (owner.get("manual") is True and owner.get("reservation") and "egress" in owner
                and not runtime.file_stat(host.config) and set(host.state.iterdir()) == {host.owner}
                and set(ledger.iterdir()) == {ledger / "status.json"} and hosts.available(owner["port"])
                and owner["reservation"] == reservation_snapshot(home, owner["port"]))
    except hosts.INVALID + (Problem,):
        return False


def reservation_plan(host):
    home, state = paths()
    host.inspect()
    owner = host.ownership()
    ledger = install.private_dir(state / "web" / host.name, home)
    named = ledger / "status.json"
    current = ledger.parent / "status.json"
    if (not owner or not untouched_reservation(host, owner)
            or owner["port"] in hosts.reserved() | hosts.reservations_for(home, host)[0]):
        raise Problem("不能确认仍为纯预留。已保留名称、端口和记录，可以另名新建。")
    with os.fdopen(engine._open_private(named, os.O_RDONLY), "rb") as handle:
        record = json.loads(handle.read(4097))
    if record != dict(name=host.name, state="action_required", action="reserve", step="listener", code="manual"):
        raise Problem("已尝试继续部署，请保留记录。")
    # Cancelling the latest reservation archives the shared status along with it.
    latest = None
    if runtime.file_stat(current):
        require_records(host.name)
        with os.fdopen(engine._open_private(current, os.O_RDONLY), "rb") as handle:
            latest = json.loads(handle.read(4097))
        if latest.get("name") == host.name and latest != record:
            raise Problem(RECORD_ERROR)
    paths_to_move = ([current] if latest == record else []) + [ledger, host.state]
    return ([f"释放本地名称 {host.name} 和端口 {owner['port']} 的预留", "归档部署记录，不修改 Clash 和已有资料"],
            (host, None, paths_to_move, [stamp(p) for p in (host.owner, host.state, named, current, ledger)]))


def dependencies():
    missing = [name for name in deps.DOWNLOADS if not deps.installed(name)]
    if deps.CLI in missing and (conflict := deps.cli_conflict()):
        raise Problem(conflict)
    return [{"name": name, "source": source,
             "destination": f"~/DevTools/cli/claude-code/{deps.CLI_VERSION}/bin" if name == deps.CLI else "应用程序（手动拖入）"}
            for name, (source, _) in deps.DOWNLOADS.items() if name in missing]


def manual_route(home, host, request, port, group, public, reason):
    payload, landing, _ = routes.route_input(request["route"], port)
    route = payload["route"]
    first = dict(payload["node"], name=payload["alias"])
    root = home / runtime.CLASH_DIR
    config = catalog.document(catalog.LocalFiles(root).read(Path("clash-verge.yaml")))
    missing, differences = [], []
    safe_fields = routes.COMMON_PROXY_OPTIONS | set().union(*routes.PROXY_OPTIONS.values()) | {
        "dialer-proxy", "proxy", "proxies", "listen"}
    entries = (("proxies", first, "首跳"), ("proxies", route["proxies"], "落地"),
               ("proxy-groups", route["proxy-groups"], "专用组"), ("listeners", route["listeners"], "监听"))
    conflict = False
    for key, entry, label in entries:
        rows = config.get(key)
        matches = [row for row in rows if isinstance(row, dict) and row.get("name") == entry["name"]] \
            if isinstance(rows, list) else []
        if matches == [entry]:
            continue
        missing.append(label)
        conflict = conflict or bool(matches)
        if len(matches) != 1:
            differences.append(label + ("名称重复" if matches else "未找到指定名称"))
            continue
        actual = matches[0]
        changed = {k for k in entry.keys() | actual.keys()
                   if k not in actual or k not in entry or actual[k] != entry[k]}
        names = sorted(changed & safe_fields)
        if changed - safe_fields:
            names.append("其他参数")
        differences.append(label + "需核对 " + "、".join(names))
    if not runtime.protected_rules(config.get("rules")):
        missing.append("防直连规则")
    owner = host.ownership() if missing and request["resume"] and not conflict else None
    if owner and owner.get("manual") is True and owner.get("reservation"):
        # A legacy reservation keeps its manual owner after the extensions have been written.
        info = hosts.route_options(root)
        disk = info["candidate"]
        if (info["compatible"] and not info["inherited"] and port not in hosts.claimed_ports(config)
                and runtime.protected_rules(disk.get("rules"))
                and all([row for row in disk.get(key, []) if row.get("name") == entry["name"]] == [entry]
                        for key, entry, _ in entries)):
            public.update(action="reload")
            return None
    if missing or not request["resume"]:
        public.update(action="reload" if request["resume"] else "reserve", manual=reason,
                      group=group, first=first["name"], needs=missing, differences=differences)
        return None
    return root, landing, [first["name"]], first, route


def plan(request):
    if os.geteuid() == 0 or not deps.supported():
        raise Problem("请在 Apple Silicon Mac 上以当前登录用户运行。")
    require_records(request.get("name"))
    home, _ = paths()
    if request.get("dependencies"):
        missing = dependencies()
        if not missing:
            raise Problem("所需应用均已安装，请刷新后继续。")
        return InstallOnly({"action": "install", "missing": missing, "maintenance": False,
                            "package": missing[0]["name"]}), None
    host, profile, app, port, expected, group, subscription, manual, external = hosts.select(
        request, untouched=untouched_reservation)
    exists = install.inspect_app(app, home, host.bundle)
    missing = dependencies()
    public = {"name": host.name, "port": port, "new_app": not exists, "missing": missing,
              "maintenance": False, "relaunch": False, "action": "publish"}
    identity = ()
    probe = None
    tools = network = None
    if missing:
        public.update(action="install", package=missing[0]["name"])
    else:
        tools = install.installed_tools(home)
        try:
            if manual and request.get("route"):
                probe = manual_route(home, host, request, port, group, public, manual)
                if not probe:
                    raise runtime.ListenerMissing()
            elif request.get("route"):
                route = request["route"]
                network, chain, first, landing = routes._plan(route, host_port=port)
                if network.group != group or network.port != port:
                    raise Problem("专用连接发生变化，请重试。")
                if network.changed:
                    raise runtime.ListenerMissing("需要写入当前订阅扩展")
            state = runtime.check_listener(home, port, tools["ruby"], group, tools["nc"], external=external)
            if state.problem:
                raise Problem(state.problem)
            identity = state.identity
            public.update(tun=True, ipv6=True, networkMessage=runtime.network_notice(state.checks))
            if network:
                probe = (network.root, landing, chain, first, routes.dedicated_route(route, chain[-1], port))
            elif not probe and group.startswith("asvm-host-"):
                saved = runtime.read_listener(home, port, tools["ruby"], group)
                if saved[5]:
                    first, outbound = saved[5]
                    dedicated = routes.dedicated_entries(group, port, outbound)
                    dedicated["listeners"] = saved[-1]
                    probe = (home / runtime.CLASH_DIR, outbound, [first["name"]], first, dedicated)
            if runtime.chrome_running(tools["ps"], profile, port) != "stopped":
                raise Problem(MESSAGES["browser"])
        except SetupError as error:
            raise Problem(str(error)) from None
        except runtime.ListenerMissing:
            if manual:
                if public["action"] not in ("reserve", "reload"):
                    raise Problem(manual + "。请在原配置恢复专用监听并重载后重试，本工具不会改写。") from None
            else:
                try:
                    network = network or clash.preview_network(home / runtime.CLASH_DIR, port, group,
                                                    ruby=tools["ruby"], mihomo=tools["mihomo"])
                except runtime.SetupError:
                    raise Problem("无法生成监听预览。请核对当前订阅的唯一普通组名、端口占用、扩展及离线缓存。") from None
                public.update(action="listener" if network.changed else "reload",
                              maintenance=network.changed, relaunch=network.requires_relaunch,
                              new_listener_list=network.new_listener_list, cloned=network.cloned)
        except runtime.SetupError:
            raise Problem("请打开 Clash Verge，切换到原订阅并重载。核对专用监听是否仅绑定所选代理组且未与其他端口冲突。") from None
    digest = network.preview_digest if network else ""
    watched = [host.owner, host.entry, app, app / "Contents/Info.plist", app / "Contents/MacOS/launch", host.config,
               home / runtime.CLASH_DIR / "clash-verge.yaml", host.launcher, profile,
               profile / "Default/Preferences", runtime.isolated_paths(home, host.name)[1]]
    return Plan(public, port, expected, tools, subscription,
                tuple(stamp(path) for path in watched), digest, host, group, identity, external), probe or network


def measure_external(signature):
    path, result, _ = network_probe.host_ipv4(Path.home().resolve(), signature.port, signature.group,
                                              signature.identity[0], signature.expected, external=signature.external)
    if (path != 'pass' or (signature.expected is not None and result is not True)
            or (signature.expected is None and (not isinstance(result, IPv4Address) or not result.is_global
                                                or result.is_multicast or result.is_reserved))):
        raise Problem("未核实专用监听的实际连接和公网出口，请核对当前配置后重试。")
    return result


def progress(record):
    state, step, code = (record[key] for key in ("state", "step", "code"))
    if state not in engine.RUN_STATES or step not in STEPS or code not in MESSAGES:
        raise ValueError
    name = record.get("name")
    if name:
        runtime.isolated_paths(Path.home(), name)
    return {"state": state, "step": STEPS[step], "message": "" if state == "running" else MESSAGES[code],
            **({"name": name} if name else {})}


def progress_steps(record, result):
    action = record.get("action")
    if not isinstance(action, str) or action not in PHASES:
        raise ValueError
    phases = PHASES[action]
    current = "review" if record["step"] == "check" and record.get("review") is True else record["step"]
    labels = {**STEPS, "review": "发布前再次核对配置和入口"}
    if action == "install":
        labels["check"] = "核对安装条件"
    if action == "reserve":
        labels["listener"] = "为手动接入预留专用端口"
    if action == "listener":
        labels["listener"] = "备份配置并添加专用连接"
        labels["reload"] = "让 Clash Verge 应用新配置"
        if result.get("reload_required"):
            labels["reload"] = "重新加载配置" if record["code"] == "reload" else "重新打开 Clash Verge"
            current = "reload"
    index = phases.index(current)
    result["step"] = labels[current]
    return [{"id": key, "label": labels[key], "message": "",
             "state": "complete" if i < index else result["state"] if i == index else "pending"}
            for i, key in enumerate(phases)]


RECORD_ERROR = "无法安全读取部署记录。请核对记录的格式、归属和权限，恢复后刷新检查。"


def status(name=None):
    idle = True
    try:
        home, state = paths()
        directory = install.private_dir(state / "web", home)
        with engine._instance_lock(directory) as idle:
            if name:
                runtime.isolated_paths(home, name)
            source = install.private_dir(directory / name, home) if name else directory
            try:
                fd = engine._open_private(source / "status.json", os.O_RDONLY)
            except FileNotFoundError:
                return {"state": "idle"} if idle or name else {"state": "running", "step": STEPS["check"]}
            with os.fdopen(fd, "rb") as handle:
                raw = handle.read(4097)
            if len(raw) > 4096:
                raise ValueError
            record = json.loads(raw)
            if not isinstance(record, dict) or (name and record.get("name") != name):
                raise ValueError
            result = progress(record)
            if record["code"] == "quit":
                result["quit_required"] = True
            if record["code"] in ("reload", "reopen", "manual"):
                result["reload_required"] = True
            # Older unnamed progress predates managed environments.
            if not name and set(record) == {"state", "step", "code"}:
                return {"state": "idle"}
            if result["state"] == "idle" or (result["state"] == "complete") != (record["code"] == "done"):
                raise ValueError
            if "name" in record:
                if not record["name"] or record["name"] in envs.RESERVED_NAMES or "dependencies" in record:
                    raise ValueError
            elif record.get("dependencies") is not True:
                raise ValueError
            if result["state"] == "running" and idle:
                result.update(state="action_required", message=MESSAGES["interrupted"])
            if "action" in record:  # Older ledgers only identify the current operation.
                result["steps"] = progress_steps(record, result)
            if idle and record.get("dependencies") and result["state"] in ("action_required", "failed"):
                package = record.get("package") or (deps.CLI if record["code"] == "installed" else record["code"])
                if package not in deps.DOWNLOADS and all(deps.installed(k) for k in deps.DOWNLOADS):
                    return {"state": "idle"}
                if package in deps.DOWNLOADS and deps.installed(package):
                    return {"state": "idle"}
            if not idle and not name and result["state"] != "running":
                return {"state": "running", "step": "正在同步部署进度"}
            return result
    except hosts.INVALID:
        return {"state": "action_required" if idle else "running", "step": "读取部署记录",
                "record_error": True, "message": RECORD_ERROR}


def require_records(name):
    if status().get("record_error") or (name and status(name).get("record_error")):
        raise Problem(RECORD_ERROR)


def run(request, expected_signature):
    home, state = paths()
    directory = install.private_dir(state / "web", home)
    state.mkdir(mode=0o700, parents=True, exist_ok=True)
    directory.mkdir(mode=0o700, exist_ok=True)
    with engine._instance_lock(directory, create=True) as acquired:
        if not acquired:
            raise Problem("另一个主机部署正在运行，请稍后查看进度。")
        host = expected_signature.host
        require_records(host.name if host else None)
        record = {"name": host.name} if host else {"dependencies": True}
        record["action"] = expected_signature.public["action"]
        if record["action"] == "install":
            record["package"] = expected_signature.public["package"]

        def save(step, state="running", code=None):
            record.update(step=step, state=state, code=code or step)
            engine._write_progress(directory, record)
            if host:
                ledger = install.private_dir(directory / host.name, home)
                ledger.mkdir(mode=0o700, exist_ok=True)
                engine._write_progress(ledger, record)

        save("check")
        try:
            signature, network = plan(request)
            if signature != expected_signature:
                return save("check", "action_required")
            public = signature.public
            save("dependencies")
            downloads = install.private_dir(directory / "installers", home)
            if public["action"] == "install":
                name = public["package"]
                if name == deps.CLI:
                    deps.install(name)
                    if not deps.installed(name):
                        return save("dependencies", "failed")
                    return save("dependencies", "action_required", "installed")
                downloads.mkdir(mode=0o700, exist_ok=True)
                deps.open_installer(name, downloads)
                return save("dependencies", "action_required", name)
            save("listener")
            if not host.ownership():
                claim = {"name": host.name, "port": signature.port, "choice": envs.choice_digest(signature.group)}
                if request.get("route") or signature.external:
                    claim["egress"] = str(signature.expected)
                if signature.external:
                    claim["external"] = signature.external
                if public["action"] == "reserve":
                    if not hosts.available(signature.port):
                        return save("listener", "action_required", "check")
                    claim["manual"] = True
                    try:
                        claim["reservation"] = reservation_snapshot(home, signature.port)
                    except hosts.INVALID + (Problem,):
                        pass  # A reservation may still proceed, but cannot be safely released from the console.
                with install.install_lock(state):
                    if plan(request)[0] != signature:
                        return save("listener", "action_required", "check")
                    host.state.mkdir(mode=0o700, parents=True, exist_ok=False)
                    install.write_file(host.owner, json.dumps(claim).encode(), 0o600, exclusive=True)
                    signature = signature._replace(stamps=(stamp(host.owner), *signature.stamps[1:]))
                request = {**request, "resume": True}
            if public["action"] == "reserve":
                return save("listener", "action_required", "manual")
            if public["action"] == "listener":
                try:
                    if (not network.reuse_port and not hosts.available(signature.port)) or plan(request)[0] != signature:
                        return save("listener", "action_required", "check")
                    clash.apply_network(network, state / "network-backups", maintenance_confirmed=True)
                except runtime.SetupError as error:
                    if network.requires_relaunch and str(error).startswith("更新扩展引用前"):
                        return save("listener", "action_required", "quit")
                    raise
                return save("listener", "action_required", "reopen" if network.requires_relaunch else "reload")
            if public["action"] != "publish":
                return save("listener", "action_required")
            port, expected, tools = signature.port, signature.expected, signature.tools
            save("exit")
            if network:
                root, landing, chain, first, route = network
                routes.verify_connection(root, port, landing["server"], landing["port"], chain, first,
                                         route=route, host_pid=signature.identity[0])
            if runtime.check_listener(home, port, tools["ruby"], signature.group, tools["nc"],
                                      external=signature.external).require() != signature.identity:
                return save("check", "action_required")
            if signature.external:
                measure_external(signature)
            else:
                runtime.check_proxy(port, expected, tools)
            with install.install_lock(state):
                record["review"] = True
                save("check")
                if plan(request)[0] != signature:
                    return save("check", "action_required")
                save("command")
                envs.publish(host, tools, port, expected, signature.group)
                save("app")
                install.publish_app(host.app, host.entry, host.state, tools, not public["new_app"], host.bundle)
                if not host.inspect():
                    raise ValueError
            save("app", "complete", "done")
        except Exception:
            save(record["step"], "failed")
