"""Provision and verify a dedicated, two-hop Apple Silicon Lima guest."""

from contextlib import contextmanager
import fcntl
import gzip
import hmac
import ipaddress
import json
import os
from pathlib import Path
import platform
import re
import secrets
import shlex
import socket
import stat
import tempfile
import time
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from native import install, runtime, network_setup as clash
from . import ActionRequired, SetupError, guest_assets as assets
from .guest_assets import GuestError
from .network import UDP_TYPES, route_name, selection, validate_landing
from .network_catalog import document


ROOT = Path(__file__).resolve().parents[1]
TEMPLATES = ROOT / "templates"
GUEST_USER = "reviewer"
TUNNEL_PORT = 17898
INCOMING = "/var/lib/asvm-setup/incoming"
LOOPBACK_ONLY = (
    '(version 1) (allow default) (deny network-outbound (remote ip "*:*")) '
    '(allow network-outbound (remote ip "localhost:*"))'
)


def _ipv4(value, message):
    try:
        if not isinstance(value, str):
            raise ValueError
        address = ipaddress.IPv4Address(value)
        if address.is_unspecified or address.is_multicast or address.is_loopback or address.is_link_local:
            raise ValueError
        return str(address)
    except ValueError:
        raise GuestError(message) from None


def _port(value):
    return type(value) is int and 1 <= value <= 65535


def _landing(value):
    try:
        data = json.dumps(validate_landing(value), ensure_ascii=True)
        if len(data) > 32768:
            raise ValueError
    except SetupError as error:
        raise GuestError(str(error)) from None
    except (TypeError, ValueError, RecursionError):
        raise GuestError("落地代理配置格式无效或过长。") from None
    return {**json.loads(data), "name": "asvm-landing", "udp": False,
            "ip-version": "ipv4", "dialer-proxy": "asvm-first-hop"}


def _mounts(value, home):
    if not isinstance(value, list) or len(value) > 32:
        raise GuestError("挂载项目目录须为绝对路径列表。")
    if not value:
        return []
    sensitive = [home / name for name in (
        ".ssh", ".config", ".claude", ".codex", ".lima", ".lima-asvm", "Library", "DevTools/state",
    )]
    def path_parts(path):
        return tuple(part.casefold() for part in path.parts)

    def file_identity(path):
        try:
            info = path.stat()
            return info.st_dev, info.st_ino
        except FileNotFoundError:
            return None

    try:
        sensitive.extend(p for p in home.iterdir() if p.name.casefold().startswith(".claude-"))
        sensitive += [directory.resolve() for directory in sensitive]
        protected = [path_parts(directory) for directory in sensitive]
        # APFS firmlinks can expose the same directory under two absolute paths.
        protected_ids = {file_identity(directory) for directory in sensitive} - {None}
        ancestor_ids = {file_identity(parent) for directory in sensitive for parent in directory.parents} - {None}
    except (OSError, RuntimeError):
        raise GuestError("无法核对宿主敏感目录的实际位置。") from None

    def overlaps_protected_path(path):
        parts = path_parts(path)
        return any(parts[:len(other)] == other or other[:len(parts)] == parts for other in protected)

    guest_system = {"bin", "boot", "dev", "etc", "home", "lib", "lib64", "mnt", "opt", "proc",
                    "root", "run", "sbin", "sys", "tmp", "usr", "var"}
    mounts = []
    for entry in value:
        if (not isinstance(entry, str) or not Path(entry).is_absolute()
                or any(ord(c) < 32 or ord(c) == 127 for c in entry) or "{{" in entry):
            raise GuestError("挂载路径须为有效的绝对目录。")
        try:
            path = Path(entry).resolve(strict=True)
        except (OSError, RuntimeError, ValueError):
            raise GuestError("有一个待挂载目录不存在或无法读取。") from None
        if (not path.is_dir() or len(path.parts) <= 2 or path.parts[1] in guest_system
                or path == home or path in home.parents
                or overlaps_protected_path(Path(os.path.abspath(entry))) or overlaps_protected_path(path)
                or file_identity(path) in ancestor_ids
                or any(file_identity(parent) in protected_ids for parent in (path, *path.parents))
                or any(path == other or path in other.parents or other in path.parents for other in mounts)
                or "{{" in str(path) or any(not c.isprintable() for c in str(path))):
            raise GuestError("只可挂载独立的项目目录，挂载点不可重叠或覆盖敏感目录。")
        mounts.append(path)
    return sorted(str(path) for path in mounts)


def _spec(request, host_port, home):
    env = request.get("env")
    if (not isinstance(env, str) or len(env) > 40 or env == "example"
            or not re.fullmatch(r"[a-z][a-z0-9]*(?:-[a-z0-9]+)*", env)):
        raise GuestError("实例名最多 40 位，须以小写字母开头，只用小写字母、数字和短横线。")
    if "client" in request:
        if not re.fullmatch(r"[a-f0-9]{64}", request.get("source_digest", "")):
            raise GuestError("请先核实本机代理和出口。")
    elif "first_hop" in request:
        if not request.get("source_digest"):
            raise GuestError("请先检测首跳 VPS 和落地出口。")
        selection(request)
    else:
        for key in ("subscription", "node"):
            value = request.get(key)
            if not isinstance(value, str) or not value.strip() or len(value) > 1024 or not value.isprintable():
                raise GuestError("请选择已有订阅中的具体首跳节点。")
    if not _port(host_port):
        raise GuestError("宿主首跳端口无效。")
    timezone = request.get("timezone", "America/Los_Angeles")
    try:
        if not isinstance(timezone, str) or not re.fullmatch(r"[A-Za-z0-9_+-]+(?:/[A-Za-z0-9_+-]+)*", timezone):
            raise ValueError
        ZoneInfo(timezone)
    except (ZoneInfoNotFoundError, ValueError, OSError):
        raise GuestError("时区须为有效的 IANA 时区名称，例如 America/Los_Angeles。") from None
    if type(request.get("maintenance", False)) is not bool:
        raise GuestError("维护许可须明确选择。")
    if type(request.get("create", False)) is not bool or (request.get("create") and "rebind" in request):
        raise GuestError("请确认是新建还是继续部署 VM。")
    if "rebind" in request and (request["rebind"] is not True or not request.get("source_digest") or request.get("mounts")):
        raise GuestError("重新选择首跳须沿用原实例的挂载并重新测量出口。")
    return {
        "name": env, "timezone": timezone, "mounts": _mounts(request.get("mounts", []), home),
        "host_port": host_port, "landing": _landing(request.get("landing")),
        "egress_ip": _ipv4(request.get("egress_ip"), "预期公网出口需要有效的 IPv4 地址。"),
        "maintenance": request.get("maintenance", False),
        "rebind": request.get("rebind", False), "create": request.get("create", False),
        **({"client": request["client"], "first_hop_sha256": request["source_digest"]} if "client" in request else {}),
    }


def validate_request(request):
    """Validate the guest request and asset readability without reserving files or computing digests."""
    try:
        _spec(request, 1, Path.home().resolve())
        local = assets.local_assets(request.get("assets", {}), verify=False)
        if "image" in local and local["image"][1] != assets.RELEASES["image"][1]:
            raise GuestError("离线镜像须为经过首启依赖校验的 Ubuntu ARM64 版本。")
    except GuestError:
        raise
    except (OSError, ValueError, TypeError, AttributeError):
        raise GuestError("无法核对客机请求。") from None


def _render(path, values):
    text = (TEMPLATES / path).read_text(encoding="utf-8")
    return re.sub(r"__[A-Z][A-Z0-9_]+__", lambda match: str(values[match[0][2:-2]]), text)


def _firewall():
    return _render("guest/managed/firewall.nft.tmpl", {"VM_TUNNEL_PORT": TUNNEL_PORT}).rstrip()


def _yaml(ctx):
    mounts = "".join(
        f"\n  - location: {json.dumps(path, ensure_ascii=False)}\n"
        f"    mountPoint: {json.dumps(path, ensure_ascii=False)}\n    writable: false"
        for path in ctx["mounts"]
    )
    script = _render("guest/managed/firewall-boot.sh.tmpl", {"FIREWALL_RULES": _firewall()})
    # Regenerate old receipts byte-for-byte without adding a forward to new VMs.
    port = ctx["ports"].get("ORCA_PORT")
    legacy = (f'  - guestIP: "127.0.0.1"\n    guestPort: {port}\n'
              f'    hostIP: "127.0.0.1"\n    hostPort: {port}\n    proto: tcp\n') if port else ""
    return _render("lima/managed.yaml.tmpl", {
        "LEGACY_FORWARD": legacy,
        **ctx["ports"], "GUEST_UID": ctx["guest_uid"], "TIMEZONE": ctx["timezone"],
        "IMAGE_PATH": json.dumps(str(ctx["image"][0]), ensure_ascii=False), "IMAGE_DIGEST": ctx["image"][1],
        "MOUNTS": mounts or " []", "BOOT_FIREWALL": "\n".join("      " + line for line in script.splitlines()),
    }).encode()


def _proxy_config(ctx):
    resolver = "https://1.1.1.1/dns-query#asvm-landing"
    tunnel = {"name": "asvm-first-hop", "type": "http", "server": "127.0.0.1", "port": TUNNEL_PORT}
    # SSH transports TCP only. For UDP-based exits the host terminates both hops.
    proxies = ([dict(tunnel, name="asvm-landing")] if ctx["landing"]["type"] in UDP_TYPES
               else [tunnel, ctx["landing"]])
    return json.dumps({
        "mode": "rule", "log-level": "silent", "ipv6": False, "allow-lan": False,
        "tun": {
            "enable": True, "device": "tun0", "stack": "mixed", "auto-route": True, "strict-route": True,
            "auto-detect-interface": True, "dns-hijack": ["any:53", "tcp://any:53"],
            "route-exclude-address": ["192.168.5.0/24"],
        },
        "dns": {
            "enable": True, "listen": "127.0.0.1:53", "ipv6": False, "enhanced-mode": "fake-ip",
            "default-nameserver": ["1.1.1.1"], "nameserver": [resolver],
        },
        "proxies": proxies,
        "rules": ["MATCH,asvm-landing"],
    }, ensure_ascii=False, sort_keys=True).encode()


def _host_profile(ctx):
    return "".join(f"{key}={shlex.quote(str(val))}\n" for key, val in {
        "ENV_NAME": ctx["name"], "STATE_DIR": ctx["state_dir"], "LIMA_BIN": ctx["wrapper"],
        "LIMA_HOME": ctx["lima_home"], "LIMA_INSTANCE": ctx["name"], "SSH_HOST": f"lima-{ctx['name']}",
        "GUEST_USER": GUEST_USER, "GUEST_UID": ctx["guest_uid"],
        **ctx["ports"], "VM_TUNNEL_PORT": TUNNEL_PORT, "HOST_PROXY_PORT": ctx["host_port"],
        "EGRESS_IP": ctx["egress_ip"], "EGRESS_TZ": ctx["timezone"], "LANDING_IP": ctx["landing"]["server"],
        "FIRST_HOP_SHA256": ctx["first_hop_sha256"],
        **({"ASVM_CLIENT": ctx["client"], "LANDING_PORT": ctx["landing"]["port"]} if "client" in ctx else {}),
        **({"ASVM_UDP_GROUP": ctx["udp_group"]} if ctx.get("udp_group") else {}),
        "ASVM_COMMAND_PATH": "", "AGENTSPEED_KEY_FILE": "",
    }.items()).encode()


def _read_file(path):
    info = path.lstat()
    if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_uid != os.getuid() or info.st_mode & 0o022:
        raise GuestError("发现无法确认归属的实例文件，部署已暂停。")
    return path.read_bytes()


def _port_free(port):
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as listener:
            listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            listener.bind(("127.0.0.1", port))
            listener.listen(1)
        return True
    except OSError:
        return False


def profiles():
    if ROOT.parent == Path.home().resolve() / "DevTools/tools/asvm/releases":
        directory = Path.home().resolve() / "DevTools/state/asvm/envs"
        for path in (directory.parent.parent.parent, directory.parent.parent, directory.parent, directory):
            info = path.lstat()
            if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o022:
                raise GuestError("请检查实例配置目录的权限与归属。")
        assets.private_dir(directory, create=False)
        return directory
    return ROOT / "envs"


def vm_ports(*, listener_sources=None):
    from . import instances
    forwarded, listeners = set(), set()
    for marker in profiles().glob("*/.asvm-owner.json"):
        if marker.parent.is_symlink():
            raise GuestError("发现无法确认归属的实例目录。")
        data = json.loads(_read_file(marker))
        forwarded.update(data["ports"].values())
        if "host_port" in data:
            listeners.add(data["host_port"])
            if listener_sources is not None:
                listener_sources.append((data["host_port"], marker, data))
    items = (instances.control_profile_items() if listener_sources is not None else
             ((None, values) for values in instances.control_profiles()))
    for config, values in items:
        for key in ("SSH_LOCAL_PORT", "BROWSER_VNC_PORT", "ORCA_PORT", "HOST_PROXY_PORT"):
            if key not in values or (key in ("ORCA_PORT", "SSH_LOCAL_PORT") and values[key] == ""):
                continue
            port = int(values[key])
            if key == "HOST_PROXY_PORT":
                listeners.add(port)
                if listener_sources is not None:
                    listener_sources.append((port, config, values))
            else:
                forwarded.add(port)
    if not all(map(_port, forwarded | listeners)):
        raise GuestError("无法确认已有 VM 的端口。")
    return forwarded, listeners


def reserved_ports():
    forwarded, listeners = vm_ports()
    return forwarded | listeners


def _allocate(ctx, claimed=None):
    claimed = (reserved_ports() if claimed is None else claimed) | {ctx["host_port"]}
    first = 20000 + int(assets.digest(ctx["name"].encode())[:8], 16) % 7000 * 3
    for offset in range(7000):
        start = 20000 + (first - 20000 + offset * 3) % 21000
        ports = {"SSH_LOCAL_PORT": start, "BROWSER_VNC_PORT": start + 2}
        if not claimed.intersection(ports.values()) and all(map(_port_free, ports.values())):
            return ports
    raise GuestError("无法为 SSH 和浏览器分配互不冲突的宿主端口。")


@contextmanager
def _lock(ctx):
    descriptor = os.open(ctx["lima_home"] / ".asvm-prepare.lock",
                         os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
    with os.fdopen(descriptor, "rb") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        yield


def _lima(ctx, *args, message, timeout=30):
    return assets.run([str(ctx["wrapper"]), *args], message, timeout=timeout, env=ctx["env"]).stdout


def _state(ctx):
    raw = _lima(ctx, "list", "--format", "{{.Status}}", ctx["name"], message="无法查询 Lima 实例状态。")
    return raw.decode("ascii", errors="replace").strip()


def _layout(ctx):
    if os.path.lexists(ctx["lima_home"]):
        assets.private_dir(ctx["lima_home"], create=False)
    for filename in ("base.yaml", "default.yaml", "override.yaml"):
        if os.path.lexists(ctx["lima_home"] / "_config" / filename):
            raise GuestError("专用 Lima 根目录存在自定义覆盖，无法保证隔离。")
    if os.path.lexists(ctx["home"] / ".lima" / ctx["name"]):
        raise GuestError("普通 Lima 目录已有同名实例，请选择另一个实例名。")
    if os.path.lexists(ctx["instance"]):
        assets.private_dir(ctx["instance"], create=False)


def _check_unclaimed(ctx, *, probe_launchd):
    if any(os.path.lexists(ctx[key]) for key in ("profile_dir", "instance", "state_dir")):
        raise GuestError("已有同名实例或目录，无法确认归属，请选择另一个实例名。")
    domain = f"gui/{os.getuid()}"
    for unit in ("vm", "proxy-tunnel", "agentspeed-key", "schedule"):
        label = f"local.{ctx['name']}.{unit}"
        if os.path.lexists(ctx["home"] / "Library/LaunchAgents" / (label + ".plist")):
            raise GuestError("已有同名宿主服务，无法确认归属。")
        if probe_launchd:
            result = assets.run(["/bin/launchctl", "print", f"{domain}/{label}"],
                                "无法核对当前登录用户的宿主服务。", allowed=(0, 113))
            if result.returncode == 0:
                raise GuestError("已有同名宿主服务，无法确认归属。")


def _save_owner(ctx, owner):
    assets.atomic_write(ctx["marker"], json.dumps(owner, sort_keys=True).encode() + b"\n")


def _proxy_fingerprint(ctx):
    key = _read_file(ctx["state_dir"] / ".asvm-config-key")
    if len(key) != 32:
        raise GuestError("客机配置匹配记录无效。")
    config = _proxy_config(ctx)
    if ctx["landing"]["type"] in UDP_TYPES:
        config += json.dumps(ctx["landing"], sort_keys=True).encode()
    return hmac.new(key, config, "sha256").hexdigest()


def _guest_active(ctx):
    pid_file = ctx["instance"] / "ha.pid"
    try:
        pid = int(_read_file(pid_file))
        if pid <= 1:
            return False
        os.kill(pid, 0)
        return True
    except GuestError:
        raise
    except (FileNotFoundError, ProcessLookupError, ValueError):
        return False


def _tunnel_changed(ctx, current):
    values = dict(line.split(b"=", 1) for line in current.splitlines() if b"=" in line)
    if values.get(b"HOST_PROXY_PORT") != str(ctx["host_port"]).encode():
        return True
    if "client" in ctx or b"ASVM_CLIENT" in values:
        return (values.get(b"ASVM_CLIENT") != ctx.get("client", "").encode()
                or values.get(b"FIRST_HOP_SHA256") != ctx.get("first_hop_sha256", "").encode())
    return False


def _selection(ctx, *, formal=False):
    from .hosts import host_ports
    if ctx.get("create"):
        check_new(ctx["name"], probe_launchd=formal)
    else:
        _layout(ctx)
    protected = host_ports(ctx["home"])
    if ctx["host_port"] in protected:
        raise GuestError("首跳端口已绑定主机专用环境，请选择其他端口。")
    forwarded, listeners = vm_ports()
    if ctx["host_port"] in forwarded:
        raise GuestError("宿主首跳端口与已有 VM 的转发端口重叠。")
    owner = None
    maintenance = False
    exists = os.path.lexists(ctx["instance"])
    if ctx.get("rebind") and not (exists and os.path.lexists(ctx["marker"])):
        raise GuestError("未找到原 VM 磁盘或归属记录，无法维护首跳。")
    if not ctx.get("create") and os.path.lexists(ctx["marker"]):
        assets.private_dir(ctx["profile_dir"], create=False)
        if os.path.lexists(ctx["state_dir"]):
            assets.private_dir(ctx["state_dir"], create=False)
        owner = json.loads(_read_file(ctx["marker"]))
        check_owned(ctx, owner, probe_launchd=True)
        ctx["ports"] = owner["ports"]
        if (owner["version"] != 1 or set(ctx["ports"]) not in (
                {"SSH_LOCAL_PORT", "BROWSER_VNC_PORT"}, {"SSH_LOCAL_PORT", "ORCA_PORT", "BROWSER_VNC_PORT"})
                or len(set(ctx["ports"].values())) != len(ctx["ports"]) or not all(map(_port, ctx["ports"].values()))):
            raise GuestError("实例归属记录无效。")
        source = _read_file(ctx["source"]) if os.path.lexists(ctx["source"]) else None
        if exists and source is None:
            raise GuestError("实例源 YAML 缺失，已保留原磁盘。请从备份恢复原配置后重试。")
        if ctx.get("reuse_mounts") and source is not None:
            # Never adopt paths from an edited file. Regeneration below also verifies every mount option.
            if assets.digest(source) != owner["yaml_sha256"]:
                raise GuestError("实例源 YAML 与安装记录不一致，请核对后重试。")
            ctx["mounts"] = _mounts([row["location"] for row in document(source)["mounts"]], ctx["home"])
        ctx["yaml"] = _yaml(ctx)
        if assets.digest(ctx["yaml"]) != owner["yaml_sha256"]:
            raise GuestError("现有实例的挂载、镜像、客机 UID 或时区有变更，需先安排实例配置维护。")
        if source is not None and source != ctx["yaml"]:
            raise GuestError("实例源 YAML 与安装记录不一致，请核对后重试。")
        if exists:
            live = _live_yaml(ctx)
            if "live_yaml_sha256" not in owner:
                # A crash after creation can leave a disk without a receipt.
                # Verify against the authenticated source, never against itself.
                if not os.path.lexists(ctx["wrapper"]):
                    raise GuestError("已保留原磁盘。请恢复该实例的 Lima 启动入口，再重试部署。")
                _expanded_matches(ctx)
            elif owner["live_yaml_sha256"] != assets.digest(live):
                raise GuestError("实例磁盘中的 Lima 配置与源配置有差异，请先核对实例配置。")
        if not _guest_active(ctx) and not all(map(_port_free, ctx["ports"].values())):
            raise GuestError("实例预留的本机端口已被占用。")
        old = ctx["state_dir"] / "env.sh"
        if os.path.lexists(old):
            current = _read_file(old)
            maintenance = _tunnel_changed(ctx, current)
        if "proxy_fingerprint" in owner:
            maintenance = maintenance or not hmac.compare_digest(owner["proxy_fingerprint"], _proxy_fingerprint(ctx))
    else:
        if not ctx.get("create"):
            _check_unclaimed(ctx, probe_launchd=formal)
        ctx["ports"] = _allocate(ctx, protected | forwarded | listeners)
        ctx["yaml"] = _yaml(ctx)
    if protected.intersection(ctx["ports"].values()):
        raise GuestError("实例端口与主机预留端口重叠。")
    if ctx["host_port"] in ctx["ports"].values():
        raise GuestError("宿主首跳端口与实例端口重叠。")
    return {
        "ports": {k: v for k, v in ctx["ports"].items() if k != "ORCA_PORT"}, "instance": "existing" if exists else "new",
        "requires_maintenance": maintenance or ctx.get("rebind", False),
    }, owner


def _wrapper(ctx, binary):
    return (
        "#!/bin/sh\nset -eu\n"
        f"export LIMA_HOME={shlex.quote(str(ctx['lima_home']))}\n"
        "unset LIMA_INSTANCE LIMA_SHELLENV_ALLOW LIMA_SHELLENV_BLOCK SSH\n"
        f"exec /usr/bin/sandbox-exec -p {shlex.quote(LOOPBACK_ONLY)} "
        f"{shlex.quote(str(binary))} \"$@\"\n"
    ).encode()


def _prepare_profile(ctx, owner):
    if owner is None:
        owner = {"version": 1, "ports": ctx["ports"], "host_port": ctx["host_port"],
                 "yaml_sha256": assets.digest(ctx["yaml"])}
        ctx["profile_dir"].mkdir(mode=0o700)
        _save_owner(ctx, owner)
    assets.private_dir(ctx["profile_dir"])
    assets.private_dir(ctx["state_dir"])
    config_key = ctx["state_dir"] / ".asvm-config-key"
    if not os.path.lexists(config_key):
        assets.atomic_write(config_key, secrets.token_bytes(32))
    wrapper = _wrapper(ctx, ctx["lima_binary"])
    previous_wrapper = ctx["wrapper"]
    if os.path.lexists(previous_wrapper) and _read_file(previous_wrapper) != wrapper:
        raise GuestError("实例的 Lima 启动入口有变更，需先核对原安装材料。")
    owner["wrapper"] = assets.digest(wrapper)
    _save_owner(ctx, owner)
    assets.atomic_write(previous_wrapper, wrapper)
    previous_wrapper.chmod(0o700)

    assets.atomic_write(ctx["source"], ctx["yaml"])
    _lima(ctx, "validate", str(ctx["source"]), message="Lima 无法校验生成的实例配置。")
    ctx["profile"] = _host_profile(ctx)
    profiles = [assets.digest(ctx["profile"])]
    for path in (ctx["profile_path"], ctx["state_dir"] / "env.sh"):
        if not os.path.lexists(path):
            continue
        previous = _read_file(path)
        previous_sha = assets.digest(previous)
        if previous_sha not in owner.get("profiles", []):
            raise GuestError("宿主实例配置有未记录的变更，请核对后重试。")
        profiles.append(previous_sha)
    owner["profiles"] = list(dict.fromkeys(profiles))
    owner["host_port"] = ctx["host_port"]
    _save_owner(ctx, owner)


def _paths(name):
    home = Path.home().resolve()
    profile_dir = profiles() / name
    lima_home = home / ".lima-asvm"
    state_dir = home / "DevTools/state" / (name + "-vm")
    return dict(name=name, home=home, profile_dir=profile_dir, lima_home=lima_home, state_dir=state_dir,
                instance=lima_home / name, marker=profile_dir / ".asvm-owner.json",
                source=profile_dir / f"{name}.yaml", profile_path=profile_dir / "env.sh",
                wrapper=state_dir / "asvm-limactl")


def check_new(name, *, probe_launchd=False):
    from . import instances
    ctx = _paths(name)
    try:
        for path in (ctx["state_dir"].parent, ctx["home"] / "Library/LaunchAgents", ctx["home"] / ".lima"):
            runtime.home_dir(path, ctx["home"])
    except runtime.SetupError:
        raise GuestError("无法确认实例目录归属，请核对目录与链接。") from None
    _layout(ctx)
    _check_unclaimed(ctx, probe_launchd=probe_launchd)
    if any(values.get("ENV_NAME") == name for values in instances.control_profiles()):
        raise GuestError("已有同名 VM 控制入口，请从原环境继续或换名新建。")


def _context(request, host_port):
    home = Path.home().resolve()
    ctx = _spec(request, host_port, home)
    ctx["reuse_mounts"] = "source_digest" in request and not ctx["mounts"]
    cache = home / "DevTools/state/asvm-install-assets"
    ctx.update(_paths(ctx["name"]), guest_uid=os.getuid(), cache=cache)
    ctx["env"] = {"HOME": str(home), "LIMA_HOME": str(ctx["lima_home"]), "PATH": assets.SAFE_PATH, "LC_ALL": "C"}
    sha = assets.RELEASES["image"][1]
    ctx["image"] = (cache / f"image-{sha}", sha)
    return ctx


def offline_landing(ctx):
    try:
        with tempfile.TemporaryDirectory(prefix="asvm-landing-") as directory:
            stage = Path(directory).resolve()
            assets.atomic_write(stage / "candidate.yaml", _proxy_config(ctx))
            core = assets.probe_core(stage) if "client" in ctx else clash.installed_mihomo(ctx["home"])
            clash.offline_validate(stage / "empty", stage, (), core)
    except (OSError, clash.SetupError):
        raise ActionRequired("落地配置未通过离线校验，请核对协议、认证参数和本机 Mihomo。") from None


def preview(request, host_port):
    """Preview the same scoped instance and ports without reserving or downloading anything."""
    try:
        validate_request(request)
        ctx = _context(request, host_port)
        plan, _ = _selection(ctx)
        offline_landing(ctx)
        return plan
    except SetupError:
        raise
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        raise GuestError("无法确认实例归属和预留端口，请核对原实例配置。") from None


def _match_preview(plan, expected):
    if expected is not None and plan != expected:
        raise ActionRequired("实例归属、端口或维护影响有变化，请重新预览。")


def _progress(report):
    # Keep the original single-message ledger. Only milestones survive the next update.
    completed = []

    def update(message, *, done=False):
        if done and message in completed:
            return
        if report:
            report("\n".join([*completed, message]))
        if done:
            completed.append(message)
    return update


def prepare(request, host_port, *, expected_preview=None, report=None):
    """Validate and reserve inputs after the caller has observed the selected host first hop."""
    try:
        if platform.system() != "Darwin" or platform.machine() != "arm64" or not 100 <= os.getuid() != 1900:
            raise GuestError("请用 Apple Silicon Mac 的普通登录用户安装 Lima 客机。")
        validate_request(request)
        binding = request.get("_first_hop_sha256")
        if not isinstance(binding, str) or not re.fullmatch(r"[0-9a-f]{64}", binding):
            raise GuestError("缺少有效的首跳绑定，请重新预览。")
        ctx = _context(request, host_port)
        ctx["first_hop_sha256"] = binding
        if ctx["landing"]["type"] in UDP_TYPES:
            ctx["udp_group"] = route_name(request, host=False)
        home, lima_home, cache = ctx["home"], ctx["lima_home"], ctx["cache"]
        _match_preview(_selection(ctx)[0], expected_preview)
        for path in (lima_home, cache):
            assets.private_dir(path)
        ctx["assets"] = assets.local_assets(request.get("assets", {}))
        update = _progress(report)

        def downloading(message):
            nonlocal downloaded
            downloaded = True
            update(message.replace(name, label, 1))

        for name, label in (("image", "Ubuntu 镜像"), ("mihomo", "Mihomo")):
            downloaded = False
            update(f"{label} · 正在核对本地材料")
            ctx[name] = assets.cached_asset(cache, name, ctx["assets"], downloading)
            result = "已下载" if downloaded else "使用本地材料" if name in ctx["assets"] else "复用缓存"
            update(f"{label} · {result}，SHA-256 匹配", done=True)
        with gzip.open(ctx["mihomo"][0], "rb") as core:
            header = core.read(20)
        if header[:6] != b"\x7fELF\x02\x01" or header[18:20] != b"\xb7\x00":
            raise GuestError("离线 Mihomo 需要 Linux ARM64 的 gzip 发布包。")
        update("Lima · 正在核对本机版本和安装材料")
        ctx["lima_binary"] = assets.lima_binary(home, cache, ctx["assets"], update)
        update("Lima · 版本核对通过", done=True)
        update("正在核对实例归属和启动配置")
        with _lock(ctx), install.install_lock(install.private_dir(home / 'DevTools/state/claude-env-kit', home)):
            plan, owner = _selection(ctx, formal=True)
            _match_preview(plan, expected_preview)
            if plan["requires_maintenance"] and not ctx["maintenance"]:
                raise ActionRequired("现有实例的反向隧道或落地配置有变更，请确认维护后继续。")
            _prepare_profile(ctx, owner)
        update("实例启动配置已准备")
        return ctx
    except SetupError:
        raise
    except (OSError, OverflowError, TypeError, ValueError, KeyError, AttributeError, EOFError, RecursionError, runtime.SetupError):
        raise GuestError("无法准备专用实例，请检查安装材料、实例配置和本机目录权限。") from None


def _deploy(ctx, *, diff, report=None):
    command = [str(ROOT / "bin/deploy.sh"), *(["--diff"] if diff else []), ctx["name"]]
    result = assets.run(command, "宿主控制面部署检查失败，请核对实例和宿主服务。", timeout=120,
                        env=ctx["env"], allowed=(0, 1) if diff else (0,))
    if diff and result.returncode == 1 and b"  [drift]" not in result.stdout:
        raise GuestError("无法完成宿主控制面差异检查。")
    if report is not None:
        report.extend(line.decode() for line in result.stdout.splitlines() if line.startswith(b"  [drift]   "))
    return result.returncode


def _ctl(ctx, action, message, *, timeout=120, allowed=(0,)):
    return assets.run([str(ctx["state_dir"] / "ctl.sh"), *action], message,
                      timeout=timeout, env=ctx["env"], allowed=allowed)


def _live_yaml(ctx):
    try:
        return _read_file(ctx["instance"] / "lima.yaml")
    except FileNotFoundError:
        raise GuestError("实例目录缺少 lima.yaml，已保留原磁盘。请从备份恢复原配置后重试。") from None


def _expanded_matches(ctx):
    with tempfile.TemporaryDirectory(prefix="asvm-expand-") as work:
        expanded = Path(work) / "expanded.yaml"
        _lima(ctx, "template", "copy", "--embed-all", str(ctx["source"]), str(expanded),
              message="无法展开 Lima 实例配置以核对归属。")
        live = _live_yaml(ctx)
        if live != expanded.read_bytes():
            raise GuestError("实例磁盘中的 Lima 配置与源配置有差异，请先核对实例配置。")
        return assets.digest(live)


CONTROLS = ("ctl.sh", "proxy-tunnel.sh", "open-claude-browser.sh", "status-panel.py",
            "status-panel.html", "guest-firefox-audit.py")


def control_paths(ctx):
    agents = ctx["home"] / "Library/LaunchAgents"
    return [ctx["state_dir"] / file for file in CONTROLS] + [
        agents / f"local.{ctx['name']}.{unit}.plist" for unit in ("vm", "proxy-tunnel")]


def control_digest(ctx, path):
    if path.name in CONTROLS:
        return assets.digest((ROOT / "host" / path.name).read_bytes())
    unit = path.name.split(".")[-2]
    values = dict(ENV_NAME=ctx["name"], STATE_DIR=ctx["state_dir"], LIMA_BIN=ctx["wrapper"],
                  LIMA_BIN_DIR=ctx["wrapper"].parent, LIMA_HOME=ctx["lima_home"], LIMA_INSTANCE=ctx["name"])
    return assets.digest(_render(f"launchd/{unit}.plist.tmpl", values).encode())


def check_owned(ctx, owner, *, probe_launchd=False):
    state, name = ctx["state_dir"], ctx["name"]
    agents = ctx["home"] / "Library/LaunchAgents"
    try:
        for directory in (state, agents):
            runtime.home_dir(directory, ctx["home"])
    except runtime.SetupError:
        raise GuestError("无法确认控制目录归属，请检查目录和权限。") from None
    for unit in ("schedule", "agentspeed-key"):
        label = f"local.{name}.{unit}"
        if os.path.lexists(agents / (label + ".plist")) or (probe_launchd and assets.run(
                ["/bin/launchctl", "print", f"gui/{os.getuid()}/{label}"],
                "无法检查历史服务。", allowed=(0, 113)).returncode == 0):
            raise GuestError("发现额外服务或历史调度，请在原环境核对。")
    if list(state.glob(".schedule*")) or os.path.lexists(state / ".drain-notified-date"):
        raise GuestError("发现历史调度记录，已保留原文件。")
    profiles = owner.get("profiles", [])
    expected = {state / "env.sh": profiles, ctx["profile_path"]: profiles,
                state / "pair-orca": [owner.get("pair"), owner.get("pending_pair")],
                ctx["wrapper"]: [owner.get("wrapper")]}
    actual = {}
    controls = control_paths(ctx)
    for path in controls:
        expected[path] = [owner.get("controls", {}).get(path.name), owner.get("pending_controls", {}).get(path.name)]
    for path, known in expected.items():
        old = assets.digest(_read_file(path)) if os.path.lexists(path) else None
        if old and not owner.get("controls"):
            # Interrupted older installers may predate the first complete control receipt.
            if path in controls:
                known.append(control_digest(ctx, path))
            elif path == ctx["wrapper"] and not owner.get("wrapper"):
                root = ctx["home"] / "DevTools/containers/lima"
                candidates = [root / "2.3.0/bin/limactl", (root / "current/bin/limactl").resolve()]
                candidates.extend(ctx["cache"].glob("lima-install-*/bin/limactl"))
                known.extend(assets.digest(_wrapper(ctx, binary)) for binary in candidates)
        if old and old not in known:
            raise GuestError(f"{path.name} 与安装记录不符，已保留原文件，请先核对。")
        actual[path] = old
    return actual


def sync_controls(ctx, owner):
    actual = check_owned(ctx, owner, probe_launchd=True)
    paths = control_paths(ctx)
    # A prior deployment can have installed only some of its pending files.
    # Save the verified mixture and the next target in one atomic receipt.
    pending = {p.name: control_digest(ctx, p) for p in paths}
    # Missing files are normal after uninstall. Keep their last receipt so
    # an interrupted restore stays managed and cannot use legacy adoption.
    owner.setdefault("controls", {}).update(
        {p.name: actual[p] for p in paths if actual[p] is not None})
    owner["pending_controls"] = pending
    _save_owner(ctx, owner)
    _deploy(ctx, diff=False)
    if _deploy(ctx, diff=True):
        raise GuestError("宿主控制面部署后仍有差异。")
    if any(assets.digest(_read_file(p)) != pending[p.name] for p in paths):
        raise GuestError("同步期间控制文件发生变化，请重新核对。")
    owner["controls"] = owner.pop("pending_controls")
    _save_owner(ctx, owner)


def create(ctx, report=None):
    """Create a reserved instance, sync host controls and start the managed tunnel."""
    update = _progress(report)
    try:
        with _lock(ctx):
            _layout(ctx)
            owner = json.loads(_read_file(ctx["marker"]))
            check_owned(ctx, owner, probe_launchd=True)
            if (_read_file(ctx["source"]) != ctx["yaml"] or owner["yaml_sha256"] != assets.digest(ctx["yaml"])
                    or owner.get("wrapper") != assets.digest(_read_file(ctx["wrapper"]))):
                raise GuestError("控制入口或源配置已变化，请重新预览。")
            if _mounts(ctx["mounts"], ctx["home"]) != ctx["mounts"]:
                raise ActionRequired("只读挂载目录发生变化，请重新预览。")
            existing = os.path.lexists(ctx["instance"])
            if ctx.get("create") and existing:
                raise GuestError("新建期间出现同名磁盘，已保留原文件，请先核对。")
            if ctx.get("rebind") and (not existing or not ctx["maintenance"]):
                raise GuestError("原 VM 或维护许可已失效，请重新预览。")
            if existing:
                _live_yaml(ctx)
            if (not existing or _state(ctx) == "Stopped") and not all(map(_port_free, ctx["ports"].values())):
                raise GuestError("实例预留的本机端口已被占用。")
            if not existing:
                update("正在创建 Lima 实例和磁盘")
                _lima(ctx, "create", "--tty=false", "--name", ctx["name"], str(ctx["source"]),
                      message="Lima 创建实例失败，可重试并保留已准备的材料。", timeout=180)
            live_sha = _expanded_matches(ctx)
            if existing and "live_yaml_sha256" in owner and owner["live_yaml_sha256"] != live_sha:
                raise GuestError("实例磁盘中的 Lima 配置与安装记录有差异，请先核对实例配置。")
            update("已复用原 VM 和磁盘" if existing else "已创建 VM 和磁盘", done=True)
            owner = json.loads(_read_file(ctx["marker"]))
            owner["live_yaml_sha256"] = live_sha
            _save_owner(ctx, owner)
            if _state(ctx) not in {"Running", "Stopped"}:
                raise GuestError("Lima 实例未处于可继续的启动状态，请核对实例状态。")
            check_owned(ctx, owner, probe_launchd=True)
            live_profile = ctx["state_dir"] / "env.sh"
            changed = os.path.lexists(live_profile) and _tunnel_changed(ctx, _read_file(live_profile))
            if changed and not ctx["maintenance"]:
                raise GuestError("反向隧道的宿主端口或首跳有变更，请确认维护后继续。")
            update("正在核对宿主控制入口和反向隧道配置")
            if changed:
                _ctl(ctx, ["tunnel-stop"], "无法停止当前实例的反向隧道。")
            assets.atomic_write(ctx["profile_path"], ctx["profile"])
            if _deploy(ctx, diff=True):
                sync_controls(ctx, owner)
            elif not owner.get("controls") or owner.get("pending_controls"):
                owner.pop("pending_controls", None)
                owner["controls"] = {p.name: control_digest(ctx, p) for p in control_paths(ctx)}
                _save_owner(ctx, owner)
            message = "VM 或反向隧道尚未就绪，检查首启材料与宿主监听后可继续部署。"
            update("正在启动 VM 和反向隧道")
            _ctl(ctx, ["vm-start"], message, timeout=120)
            update("VM 和反向隧道启动检查通过")
    except OSError:
        raise GuestError("无法创建或读取专用 Lima 实例的部署文件。") from None


def _ssh_args(ctx, command):
    return [
        "/usr/bin/ssh", "-T", "-F", str(ctx["instance"] / "ssh.config"), "-S", "none",
        "-o", "ControlMaster=no", "-o", "BatchMode=yes", "-o", "ConnectTimeout=5",
        "-o", "ServerAliveInterval=5", "-o", "ServerAliveCountMax=2", f"lima-{ctx['name']}", command,
    ]


def _ssh(ctx, command, message, *, input=None, stdin=None, timeout=30, allowed=(0,)):
    return assets.run(_ssh_args(ctx, command), message, input=input, stdin=stdin,
                      timeout=timeout, env=ctx["env"], allowed=allowed)


def _guest_script(ctx, source, message, *, timeout=30):
    return _ssh(ctx, "sudo -n -- /bin/sh -s", message, input=source.encode(), timeout=timeout).stdout


def _put(ctx, name, data):
    script = (
        f"install -d -m 0700 {INCOMING}; umask 077; "
        f'tmp=$(mktemp {INCOMING}/.incoming.XXXXXX); trap \'rm -f "$tmp"\' EXIT; '
        f'cat >"$tmp"; mv -f "$tmp" {INCOMING}/{name}'
    )
    command = "sudo -n -- /bin/sh -ec " + shlex.quote(script)
    message = "通过客机管理通道写入安装材料失败。"
    if isinstance(data, bytes):
        _ssh(ctx, command, message, input=data, timeout=150)
    else:
        try:
            with data.open("rb") as src:
                _ssh(ctx, command, message, stdin=src, timeout=220)
        except OSError:
            raise GuestError(message) from None


def _firewall_gate(ctx):
    source = _render("guest/managed/firewall-check.sh.tmpl", {
        "GUEST_UID": ctx["guest_uid"], "FIREWALL_RULES": _firewall(),
        "TIMEZONE": ctx["timezone"], "VM_TUNNEL_PORT": TUNNEL_PORT,
    })
    deadline = time.monotonic() + 60
    while True:
        status = _ssh(ctx, "sudo -n -- test -f /var/lib/asvm-setup/provisioned",
                      "客机管理通道未就绪。", timeout=10, allowed=(0, 1))
        if status.returncode == 0:
            break
        if time.monotonic() >= deadline:
            raise GuestError("客机首启没有完成，请检查 Lima 启动状态。")
        time.sleep(2)
    _guest_script(ctx, source, "客机防火墙、系统时区或反向隧道未通过隔离检查。", timeout=12)
    mounts = _ssh(ctx, 'findmnt -J -t virtiofs -o TARGET,VFS-OPTIONS || test "$?" = 1',
                  "无法检查客机挂载。").stdout
    try:
        entries = json.loads(mounts)["filesystems"] if mounts.strip() else []
        actual = {entry["target"]: entry["vfs-options"].split(",") for entry in entries}
        if set(actual) != set(ctx["mounts"]) or any("ro" not in opts for opts in actual.values()):
            raise ValueError
    except (KeyError, TypeError, ValueError, AttributeError):
        raise GuestError("客机挂载与申请的只读项目目录不一致。") from None


def network(ctx, report=None):
    """Load and prove the firewall before transferring the offline core and private proxy."""
    update = _progress(report)
    update("正在检查客机防火墙")
    _firewall_gate(ctx)
    update("防火墙检查通过", done=True)
    update("正在配置并校验 Mihomo 网络服务")
    archive, expected = ctx["mihomo"]
    _put(ctx, "core.gz", archive)
    _put(ctx, "proxy.json", _proxy_config(ctx))
    _put(ctx, "network.service", (TEMPLATES / "guest/managed/network.service").read_bytes())
    _guest_script(ctx, _render("guest/managed/network-install.sh.tmpl", {
        "INCOMING": INCOMING, "CORE_SHA": expected, "MAINTENANCE": int(ctx["maintenance"]),
    }), "Mihomo 安装或配置校验失败。若修改已有落地配置，请确认维护后重试。", timeout=100)
    try:
        with _lock(ctx):
            owner = json.loads(_read_file(ctx["marker"]))
            owner["proxy_fingerprint"] = _proxy_fingerprint(ctx)
            _save_owner(ctx, owner)
    except (OSError, ValueError, TypeError):
        raise GuestError("无法保存客机网络配置的恢复记录。") from None
    update("客机网络已配置")


def verify_egress(ctx):
    """Check the guest's real HTTPS egress, reported exit timezone and local timezone."""
    _firewall_gate(ctx)
    command = (
        "systemctl is-active --quiet mihomo.service && "
        "sudo -n -u reviewer -H -- /usr/bin/curl -q -4 --noproxy '*' --proto '=https' "
        "-fsS --connect-timeout 6 --max-time 15 --max-filesize 32768 https://ipinfo.io/json"
    )
    for attempt in range(3):
        result = _ssh(ctx, command, "无法从客机访问公网出口校验服务。", timeout=20,
                      allowed=(0, 1, 6, 7, 22, 28, 35, 60))
        if result.returncode == 0:
            break
        if result.returncode == 60:
            raise GuestError("客机出口校验服务的 TLS 证书验证失败，请检查客机时间和证书信任。")
        if attempt < 2:
            time.sleep(1)
    else:
        if result.returncode == 35:
            raise GuestError("客机出口校验连续重试后 TLS 握手失败（curl 35）。请核对首跳、隧道与落地出口路径。")
        if result.returncode == 28:
            raise GuestError("客机出口校验超时（curl 28）。请检查两跳连通性及校验服务后重试。")
        raise GuestError("客机无法通过两跳访问公网出口校验服务。")
    try:
        report = json.loads(result.stdout)
        if report["ip"] == ctx["egress_ip"] and report["timezone"] == ctx["timezone"]:
            return {"status": "pass"}
    except (TypeError, ValueError, KeyError):
        pass
    raise GuestError("客机公网出口 IP 或出口时区与预期不符。")


def _apps_script(ctx):
    values = {"INCOMING": INCOMING, "MOZILLA_SHA": assets.MOZILLA_APT_KEY, "GUEST_UID": ctx["guest_uid"]}
    values.update(CLAUDE_VERSION=assets.CLAUDE_VERSION, CLAUDE_SHA256=assets.CLAUDE_SHA256,
                  CLAUDE_OFFLINE="1" if "claude" in ctx["assets"] else "")
    return _render("guest/managed/apps-install.sh.tmpl", values)


def _install_app(ctx, name, report):
    label = {"browser":"Firefox 和 noVNC", "claude":"Claude Code"}[name]
    browser = name == "browser"
    packages = "Firefox、noVNC、Git" + ("" if "claude" in ctx["assets"] else "、GPG")
    artifact = "Mozilla 软件源密钥" if browser else "Claude Code"
    stages = {
        b"packages": f"正在核对 {packages} 和依赖",
        b"mozilla": "正在准备 Mozilla 软件源密钥",
        b"sources": "正在更新 Ubuntu 和 Mozilla 软件源索引",
        b"dependencies": f"正在通过 APT 安装或更新 {packages} 和依赖",
        b"service": "正在检查 Firefox 架构并配置图形会话服务",
    } if browser else {
        b"manifest": "正在获取 Claude Code 2.1.332 官方发布清单、签名和公钥",
        b"signature": "正在用 GPG 核验官方发布清单签名",
        b"existing": "正在检查已安装的 Claude Code",
        b"install": "正在校验 SHA-256 和 ARM64 格式并安装 Claude Code",
    }
    stages[b"verify"] = f"{artifact} · 正在校验 SHA-256"
    completed = {
        b"configured": f"软件源与依赖 · 索引已更新，{packages} 已就绪",
        b"present": f"软件源与依赖 · 复用 {packages}，跳过软件源更新",
    } if browser else {
        b"signed": "官方发布清单 · GPG 签名通过",
        b"cached": "Claude Code · 复用缓存，SHA-256 匹配",
        b"offline": "Claude Code · 使用离线包，SHA-256 匹配",
        b"downloaded": "Claude Code · 下载完成，SHA-256 匹配",
        b"reused": "Claude Code · 摘要和 ARM64 格式匹配，复用原程序",
        b"installed": "Claude Code · ARM64 格式通过，已首次安装",
        b"replaced": "Claude Code · ARM64 格式通过，已替换原程序",
    }
    stage = b"install"

    def notify(line):
        nonlocal stage
        match = re.fullmatch(rb"(download|resume) ([1-3]) ([0-9]{1,12})", line)
        if match:
            stage = b"download"
            action = "续传" if match[1] == b"resume" else "下载"
            report(f"{artifact} · 第 {int(match[2])} 次{action}，已接收 {int(match[3]):,} 字节")
        elif line in stages:
            stage = line
            report(stages[line])
        elif line in completed:
            report(completed[line], done=True)

    report(f"{label} · 正在准备安装材料")
    if name in ctx["assets"]:
        path, expected = ctx["assets"][name]
        assets.check_file(path, expected, name)
        _put(ctx, name, path)
    args = _ssh_args(ctx, f"sudo -n -- /bin/sh -s -- {name}")
    code = assets.run_install(args, _apps_script(ctx).encode(), ctx["env"], notify)
    if code:
        reason = {
            80: "下载失败，请核对客机出口和下载源。",
            81: "SHA-256 校验失败，未安装。请核对安装材料。",
            82: "下载停滞或超时，请检查客机出口后重试。",
            83: "无法安全使用续传文件。请检查客机缓存归属、权限和占用情况。",
            84: "无法核验 Claude Code 2.1.332 发布清单，请核对官方发布信息和客机出口。",
            85: "发布清单签名未通过，未覆盖原程序。请核对官方签名密钥和客机时间。",
            86: "系统安装路径、文件类型或权限不安全，未覆盖原文件。",
            87: "已有版本与指定的离线包不一致，未覆盖原文件。",
            88: "安装包不是 Linux ARM64 可执行文件，未安装。",
            255: "安装通道中断，请检查客机 SSH。",
        }.get(code, "服务启动失败，请检查客机服务。" if stage == b"service" else
              "安装失败，请检查客机安装材料、软件源和磁盘空间。")
        raise GuestError(label + " " + reason)


def _browser_script(ctx):
    template = TEMPLATES / "guest/claude-review/claude-browser-session.sh"
    return (template.read_text().replace("TZ=America/New_York", f"TZ={ctx['timezone']}")
            .replace("/.mozilla/firefox/claude-review", "/.mozilla/firefox/asvm")
            .replace("16080", str(ctx["ports"]["BROWSER_VNC_PORT"])))


def apps(ctx, report=None):
    """Recheck egress before guest downloads or installation."""
    update = _progress(report)
    update("正在复查客机出口和时区")
    verify_egress(ctx)
    try:
        update("正在准备 Firefox 图形会话脚本")
        _put(ctx, "browser.sh", _browser_script(ctx).encode())
        _install_app(ctx, "browser", update)
        update("Firefox 与 noVNC · 会话服务已配置", done=True)
        _install_app(ctx, "claude", update)
    except OSError:
        raise GuestError("无法读取受管的客机安装文件。") from None


def _browser_session(ctx):
    script = "/home/reviewer/.local/bin/claude-browser-session.sh"
    prefix = f"sudo -n -u reviewer -H -- {script}"
    message = "客机原生 Firefox/noVNC 图形会话未通过启动检查。"
    current = _ssh(ctx, f"{prefix} status", message).stdout.strip()
    if current == b"active":
        port = ctx["ports"]["BROWSER_VNC_PORT"]
        _ssh(ctx, f"curl -q --noproxy '*' -fsS --max-time 3 -o /dev/null http://127.0.0.1:{port}/vnc.html",
             message)
        return
    _ssh(ctx, f"{prefix} check", message)
    sample = _ssh(ctx, f"{prefix} audit-open about:home start-if-needed", message, timeout=65).stdout
    if not re.fullmatch(rb"(temporary|existing) [a-fA-F0-9]{32}\s*", sample):
        raise GuestError(message)


REQUIRED_STATUS = (
    "vm", "vm_agent", "host_proxy", "tunnel_agent", "clash_rules", "tunnel_listener", "nftables.service",
    "systemd-networkd.service", "mihomo.service", "firewall", "guest_tz",
    "guest_locale", "dns_isolation", "ipv6_isolation", "systemd_hardening", "claude_env_hygiene", "mount_boundary",
)


def idle_connections(check):
    return (check.get("status") == "not_run" and type(check.get("value")) is int
            and check["value"] == 0)


def status_state(checks, key):
    check = checks.get(key)
    if not isinstance(check, dict):
        return "unknown"
    if key == "clash_connections" and idle_connections(check):
        return "pass"
    state = check.get("status")
    return state if state in ("pass", "fail") else "unknown"


def readiness_result(report, returncode):
    checks, egress = report.get("checks"), report.get("egress")
    if (type(report.get("schema_version")) is not int or report["schema_version"] != 1
            or not isinstance(checks, dict) or not isinstance(egress, dict)):
        return "failed"
    required = (*REQUIRED_STATUS, "claude_binary", "clash_connections")
    if not all(key in checks for key in required):
        return "failed"
    if (returncode == 0 and report.get("ready") is True and report.get("blockers") == []
            and all(v == "pass" or (k == "clash_connections" and v == "not_run") for k, v in checks.items())
            and egress.get("checked") is True and egress.get("expected_matched") is True
            and egress.get("status") == "pass" and egress.get("reason") == "matched"):
        return "ready"
    return "failed"


def diagnostics(name, status, ready):
    try:
        snapshot, report = json.loads(status.stdout), json.loads(ready.stdout)
        checks = snapshot["checks"]
        if snapshot["environment"] != name or not isinstance(checks, dict):
            raise ValueError
        for key in (*REQUIRED_STATUS, "claude_binary"):
            if checks.get(key, {}).get("status") != "pass":
                raise GuestError(f"部署必检项 {key} 未通过或缺少证据，请检查实例诊断。")
        if status_state(checks, "clash_connections") != "pass":
            raise GuestError("首跳连接诊断未通过或缺少证据。")
        if readiness_result(report, ready.returncode) == "ready":
            return "ready"
    except GuestError:
        raise
    except (ValueError, KeyError, TypeError, AttributeError):
        pass
    raise GuestError("环境就绪检查未通过或诊断记录不完整，请检查实例服务和出口后重试。")


def verify(ctx, report=None):
    """Verify installed services; leave user login to the user."""
    update = _progress(report)
    update("正在检查宿主控制入口")
    if _deploy(ctx, diff=True):
        raise GuestError("宿主控制面仍有部署差异。")
    update("正在核对客机出口和时区")
    verify_egress(ctx)
    update("客机出口 · 地址和时区匹配", done=True)
    update("正在试运行 Claude Code 版本命令")
    command = (
        "set -eu; tmp=$(sudo -n -u reviewer -H -- mktemp -d); "
        "trap 'sudo -n -u reviewer -- rm -rf \"$tmp\"' EXIT; "
        "sudo -n -u reviewer -H -- env -i HOME=\"$tmp\" PATH=/usr/local/bin:/usr/bin:/bin "
        "DISABLE_UPDATES=1 DISABLE_AUTOUPDATER=1 timeout 12 /usr/local/bin/claude --version"
    )
    output = _ssh(ctx, command, "客机 Claude Code 启动路径未通过检查。", timeout=18).stdout
    if not re.fullmatch(re.escape(assets.CLAUDE_VERSION.encode()) + rb"(?: \(Claude Code\))?\r?\n?", output):
        raise GuestError(f"客机必须使用 Claude Code {assets.CLAUDE_VERSION}，请重新部署。")
    update("Claude Code · 命令试运行通过", done=True)
    update("正在检查 Firefox 与 noVNC 图形会话")
    _browser_session(ctx)
    update("Firefox 与 noVNC · 会话检查通过", done=True)
    update("正在检查网络隔离、系统服务和挂载边界")
    status = _ctl(ctx, ["status", "--json"], "无法读取现有控制面状态。", timeout=65, allowed=(0, 1))
    update("正在复核环境就绪状态和公网出口")
    ready = _ctl(ctx, ["ready", "--json"], "无法检查环境就绪状态。", timeout=105, allowed=(0, 1))
    readiness = diagnostics(ctx["name"], status, ready)
    update("隔离、系统服务和出口 · 检查通过")
    return {"deployed": True, "readiness": readiness, "login": "unverified",
            "deployed_version": assets.CLAUDE_VERSION,
            "state_dir": str(ctx["state_dir"])}
