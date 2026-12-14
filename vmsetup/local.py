"""Non-interactive host deployment. Only fixed messages and flags leave the installer."""
from ipaddress import IPv4Address
import json
import os
from pathlib import Path
from typing import NamedTuple, Optional

from native import dependencies as deps, environments as envs, install, network_setup as clash, runtime

from . import SetupError, engine, hosts, network as routes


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
    expected: IPv4Address
    tools: Optional[dict]
    subscription: bytes
    stamps: tuple
    network_digest: str
    host: envs.Host
    group: str


def paths():
    home = Path.home().resolve()
    return home, install.private_dir(home / "DevTools/state/claude-env-kit", home)


def stamp(path):
    info = runtime.file_stat(path)
    return (info.st_dev, info.st_ino, info.st_mtime_ns, info.st_ctime_ns, info.st_mode, info.st_size) if info else None


def dependencies():
    if os.environ.get("CLAUDE_BIN") and not deps.installed(deps.CLI):
        raise Problem(f"CLAUDE_BIN 必须指向官方 Claude Code {deps.CLI_VERSION}，请修正路径。")
    return [{"name": name, "source": source,
             "destination": f"~/DevTools/cli/claude-code/{deps.CLI_VERSION}/bin" if name == deps.CLI else "应用程序（手动拖入）"}
            for name, (source, _) in deps.DOWNLOADS.items() if not deps.installed(name)]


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
    host, profile, app, port, expected, group, subscription = hosts.select(request)
    exists = install.inspect_app(app, home, host.bundle)
    missing = dependencies()
    public = {"name": host.name, "port": port, "new_app": not exists, "missing": missing,
              "maintenance": False, "relaunch": False, "action": "publish"}
    tools = network = None
    if missing:
        public.update(action="install", package=missing[0]["name"])
    else:
        tools = install.installed_tools(home)
        try:
            if request.get("route"):
                route = request["route"]
                network, chain, first, landing = routes._plan(route, host_port=port)
                if network.group != group or network.port != port:
                    raise Problem("专用连接发生变化，请重试。")
                if network.changed:
                    raise runtime.ListenerMissing("需要写入当前订阅扩展")
            flags = runtime.check_listener(home, port, tools["ruby"], group)
            if not flags["reject"]:
                raise Problem(hosts.RULE_FIX)
            public.update(tun=flags["tun"], ipv6=flags["ipv6"])
            runtime.check_socket(port, tools)
            if network:
                routes.verify_connection(network.root, port, landing["server"], landing["port"], chain, first,
                                         route=routes.dedicated_route(route, chain[-1], port))
            if runtime.chrome_running(tools["ps"], profile, port) != "stopped":
                raise Problem(MESSAGES["browser"])
        except SetupError as error:
            raise Problem(str(error)) from None
        except runtime.ListenerMissing:
            try:
                network = network or clash.preview_network(home / runtime.CLASH_DIR, port, group,
                                                ruby=tools["ruby"], mihomo=tools["mihomo"])
            except runtime.SetupError:
                raise Problem("无法生成监听预览。请核对当前订阅的唯一普通组名、端口占用、扩展及离线缓存。") from None
            public.update(action="listener" if network.changed else "reload",
                          maintenance=network.changed, relaunch=network.requires_relaunch,
                          inherited=network.inherited, cloned=network.cloned)
        except runtime.SetupError:
            raise Problem("请打开 Clash Verge，切换到原订阅并重载。核对专用监听是否仅绑定所选代理组且未与其他端口冲突。") from None
    watched = [host.entry, app, app / "Contents/Info.plist", app / "Contents/MacOS/launch", host.config,
               home / runtime.CLASH_DIR / "clash-verge.yaml", host.launcher, profile,
               profile / "Default/Preferences", runtime.isolated_paths(home, host.name)[1]]
    return Plan(public, port, expected, tools, subscription,
                tuple(stamp(path) for path in watched), network.preview_digest if network else "", host, group), network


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
            if record["code"] in ("reload", "reopen"):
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
            for name in deps.APP_EXECUTABLES:
                dmg = downloads / (name + ".dmg")
                if runtime.own_path(dmg, directory=False) and deps.installed(name):
                    dmg.unlink()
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
                host.state.mkdir(mode=0o700, parents=True, exist_ok=False)
                claim = {"name": host.name, "port": signature.port, "choice": envs.choice_digest(signature.group)}
                if request.get("route"):
                    claim["egress"] = str(signature.expected)
                install.write_file(host.owner, json.dumps(claim).encode(), 0o600, exclusive=True)
                request = {**request, "resume": True}
            if public["action"] == "listener":
                try:
                    if not hosts.available(signature.port) or plan(request)[0] != signature:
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
