"""Plan against ownership receipts. Never adopt a discovered legacy runtime."""
from contextlib import ExitStack
import fcntl
import json
import os
from pathlib import Path
import subprocess
import tempfile

from native import environments, install, runtime
from . import engine, guest, hosts, instances, local, release
from .guest_assets import digest, SAFE_PATH

Problem = hosts.Problem
DRIFT = '预览已过期或目标发生变化，请重新预览。'
UNOWNED = '未能确认原安装记录或文件已被修改。已保留原入口，请回到原部署环境核对。'


def version():
    return guest.ROOT.name if guest.ROOT.parent == release.root() / 'releases' else None


def managed(name):
    try:
        profile = guest.profiles() / name
        marker = profile / '.asvm-owner.json'
        return (instances.trusted(profile, directory=True, private=True)
                and instances.trusted(marker, private=True) and bool(json.loads(marker.read_bytes()).get('controls')))
    except (ValueError, AttributeError, OSError, RecursionError):
        return False


def vm_context(name):
    try:
        engine.status(name)
    except engine.SetupError:
        raise Problem("部署记录无法读取，请先恢复原记录。") from None
    home = Path.home().resolve()
    state = home / 'DevTools/state' / (name + '-vm')
    profile = guest.profiles() / name
    lima = home / '.lima-asvm'
    for path in (state, lima, lima / name, home / 'Library/LaunchAgents'):
        runtime.home_dir(path, home)
        if not instances.trusted(path, directory=True):
            raise Problem(UNOWNED)
    if (not instances.trusted(profile, directory=True, private=True)
            or not instances.trusted(state, directory=True, private=True)):
        raise Problem(UNOWNED)
    marker = profile / '.asvm-owner.json'
    owner = json.loads(release.regular(marker).read_bytes())
    source = profile / 'env.sh'
    wrapper = state / 'asvm-limactl'
    values = instances.profile(release.regular(source), home)
    if (owner['version'] != 1 or owner.get('wrapper') != digest(release.regular(wrapper).read_bytes())
            or digest(source.read_bytes()) not in owner['profiles']
            or digest(release.regular(profile / (name + '.yaml')).read_bytes()) != owner['yaml_sha256']
            or digest(release.regular(lima / name / 'lima.yaml').read_bytes()) != owner['live_yaml_sha256']
            or values['ENV_NAME'] != name or values['LIMA_INSTANCE'] != name or values['LIMA_BIN'] != str(wrapper)
            or values['LIMA_HOME'] != str(lima) or values['STATE_DIR'] != str(state)
            or values['ASVM_COMMAND_PATH'] or values['AGENTSPEED_KEY_FILE']
            or release.regular(state / 'env.sh').read_bytes() != source.read_bytes()):
        raise Problem(UNOWNED)
    ctx = dict(home=home, state_dir=state, name=name, marker=marker, wrapper=wrapper, lima_home=lima,
               env={'HOME': str(home), 'PATH': SAFE_PATH, 'LIMA_HOME': str(lima), 'LC_ALL': 'C'})
    ctx['profile_path'] = source
    return ctx, owner


def vm_plan(name, remove):
    ctx, owner = vm_context(name)
    state = ctx['state_dir']
    try:
        actual = guest.check_owned(ctx, owner, probe_launchd=True)
    except guest.GuestError as error:
        raise Problem(str(error)) from None
    if guest._state(ctx) != 'Stopped' or os.path.lexists(state / '.tunnel-enabled'):
        raise Problem('请先在实例列表停止 VM 和隧道，再预览维护。')
    files = {}
    changes = []
    for path in guest.control_paths(ctx):
        if path.suffix == '.plist':
            label = path.stem
            probe = guest.assets.run(['/bin/launchctl', 'print', f'gui/{os.getuid()}/{label}'],
                                     '无法检查服务。', allowed=(0, 113))
            if probe.returncode != 113:
                raise Problem('仍有服务已加载，请先完成停机再维护。')
        old = actual[path]
        files[path] = (old, local.stamp(path))
        if remove:
            if old:
                changes.append('移除 ' + path.name)
        elif not old:
            changes.append('补齐 ' + path.name)
        elif path.name in guest.CONTROLS and old != digest((guest.ROOT / 'host' / path.name).read_bytes()):
            changes.append('更新 ' + path.name)
        elif path.stat().st_mode & 0o777 != (0o700 if path.suffix == '.sh' else 0o600):
            changes.append('恢复权限 ' + path.name)
    report = []
    if not remove:
        guest._deploy(ctx, diff=True, report=report)
        for line in report:
            path = next((p for p in files if line.startswith(f'  [drift]   {p} (')), None)
            if path is None:
                raise Problem('还有控制文件之外的配置差异，请在原环境核对。')
            if not any(change.endswith(' ' + path.name) for change in changes):
                changes.append('更新 ' + path.name)
    return changes, (ctx, owner, files)


def host_plan(name, remove):
    host = environments.managed(Path.home().resolve(), name)
    host.inspect()
    if not host.ownership() or not host.config.is_file():
        raise Problem(UNOWNED)
    profile, _, _, port, *_ = host.data()
    if runtime.chrome_running('/bin/ps', profile, port) != 'stopped':
        raise Problem('请先关闭专用 Chrome 再维护。')
    paths = [host.entry, host.launcher, host.app]
    if remove:
        current = hosts.current_handler()
        if current is None or current and current[0] == str(host.handler):
            raise Problem('请先恢复默认链接处理器，并确认系统可读取链接归属。')
        if runtime.own_path(host.handler, True):
            if release.regular(host.state / 'handler.sha256').read_bytes() != environments.handler_digest(host.handler):
                raise Problem(UNOWNED)
            paths.append(host.handler)
        if host.app.exists() and (not host.registered() or
                {str(p.relative_to(host.app)) for p in host.app.rglob('*')} != {
                    'Contents', 'Contents/Info.plist', 'Contents/MacOS', 'Contents/MacOS/launch'}):
            raise Problem(UNOWNED)
        changes = ['移除 ' + p.name for p in paths if p.exists()]
        tools = None
    else:
        tools = install.installed_tools(Path.home().resolve())
        changes = ['补齐 ' + p.name for p in paths if not p.exists()]
        if host.entry.exists() and host.entry.read_bytes() != install.entry_script(
                install.release_path(host.state, host.entry, host.config, tools, host.name)[0], host.config):
            changes.append('更新专用运行脚本和工具路径')
        if host.app.exists() and not host.registered():
            changes.append('重新登记 Chrome 入口')
        if any(p.exists() and not os.access(p, os.X_OK) for p in paths[:2]):
            changes.append('恢复命令执行权限')
    watched = paths + [host.owner, host.config, host.app / 'Contents/MacOS/launch', host.app / 'Contents/Info.plist']
    return changes, (host, tools, paths, [local.stamp(p) for p in watched])


def preview(kind, name, remove):
    if kind == 'project':
        current = version()
        if not current:
            raise Problem('源码工作区不自动升级。请从正式版 asvm 入口检查更新。')
        data = release.latest()
        changes = [f"控制台 {current} → {data['version']}"] if release.number(data['version']) > release.number(current) else []
        return changes, (current, data)
    return (host_plan if kind == 'host' else vm_plan)(name, remove)


def retire(state, paths):
    backup = Path(tempfile.mkdtemp(prefix='.removed-', dir=state))
    moved = []
    try:
        for path in paths:
            if path.exists():
                path.rename(backup / path.name)
                moved.append(path)
    except OSError:
        for path in reversed(moved):
            if not os.path.lexists(path):
                (backup / path.name).rename(path)
        raise


def apply(kind, name, remove, plan):
    if not plan[0]:
        raise Problem(DRIFT)
    if kind == 'project':
        current, manifest = plan[1]
        with release.lock('install.lock'):
            if release.active() != current or release.latest() != manifest:
                raise Problem(DRIFT)
            release.publish(manifest, current)
        return
    with ExitStack() as locks:
        if kind == 'host':
            host, tools, paths, _ = plan[1]
            home, root = local.paths()
            directory = install.private_dir(root / 'web', home)
            locks.enter_context(install.install_lock(root))
        else:
            ctx, owner, files = plan[1]
            directory = engine._directory(name)
        if not directory or not locks.enter_context(engine._instance_lock(directory, create=True)):
            raise Problem('已有部署正在运行，请稍后重试。')
        if kind == 'vm':
            locks.enter_context(guest._lock(ctx))
            fd = engine._open_private(ctx['state_dir'] / '.vm-lifecycle.lock', os.O_RDWR | os.O_CREAT)
            locks.callback(os.close, fd)
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        if preview(kind, name, remove) != plan:
            raise Problem(DRIFT)
        if kind == 'host':
            if remove:
                retire(host.state, paths)
            else:
                install.publish_entry(home, host.entry, host.state, host.config, tools, name=name)
                install.write_file(host.launcher, install.launcher_script(host.entry), 0o700)
                install.publish_app(host.app, host.entry, host.state, tools, host.app.exists(), host.bundle)
                if not host.inspect() or not host.registered():
                    raise Problem('请重新检查入口并继续修复。')
        elif remove:
            retire(ctx['state_dir'], files)
        else:
            guest.sync_controls(ctx, owner)


def pair(name):
    ctx, owner = vm_context(name)
    target = instances.discover()[0].get(name)
    path = ctx['state_dir'] / 'pair-orca'
    if (not target or not target.can_pair(name) or target.directory != ctx['state_dir']
            or digest(release.regular(path).read_bytes()) != owner.get('pair') or target.vm_state() != 'Running'):
        raise Problem(UNOWNED)
    # Pairing secrets stay in Terminal, outside HTTP responses and web storage.
    subprocess.run(['/usr/bin/osascript', '-e', 'on run argv', '-e',
                    'tell application "Terminal" to do script (quoted form of (item 1 of argv))',
                    '-e', 'end run', str(path)], check=True, timeout=10, capture_output=True)
