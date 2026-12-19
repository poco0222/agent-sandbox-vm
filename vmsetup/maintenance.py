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


def host_files(name):
    home, state = local.paths()
    host = environments.managed(home, name)
    install.private_dir(host.state, home)
    if not runtime.own_path(host.owner, False):
        raise Problem(UNOWNED)
    profile, account, _ = runtime.isolated_paths(home, name)
    files = []

    def add(label, path, directory=True):
        try:
            if path.parent != home:
                runtime.home_dir(path.parent, home)
            if path.name == '.removed-*':
                found = any(runtime.own_path(item, True) for item in path.parent.glob(path.name))
            else:
                found = runtime.own_path(path, directory)
            status = '已存在' if found else '未发现'
        except hosts.INVALID:
            status = '无法确认'
        files.append(dict(label=label, path='~/' + str(path.relative_to(home)), state=status))

    add('控制台命令', release.root() / 'bin/asvm', False)
    add('控制台版本目录', release.root() / 'releases')
    add('指定版本 CLI 安装位置', home / install.deps.CLI_LOCATION, False)
    add('启动命令', host.launcher, False)
    add('环境入口', host.entry, False)
    add('专用 Chrome 应用', host.app)
    add('系统链接处理器', host.handler)
    add('环境配置', host.config, False)
    add('独立账号目录', account)
    add('Chrome 资料', profile)
    add('终端工作目录', home / 'DevTools/workspaces' / ('claude-' + name))
    add('入口版本目录', host.state / 'releases')
    add('环境状态', host.state)
    add('移除的入口与登记凭据', host.state / '.removed-*')
    add('取消的部署预留', state / 'web/.removed-*')
    add('部署记录', state / 'web' / name)
    add('安装包', state / 'web/installers')
    add('主机网络备份', state / 'network-backups')
    add('VM 与手动网络备份', state / 'clash-backups')
    add('检查与重置备份', state / 'backups')
    return dict(version=version(), files=files)


def host_plan(name, remove, archived_receipt=None):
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
            environments.verify_handler(host)
            paths.append(host.handler)
        changes = ['移除 ' + p.name for p in paths if p.exists()]
        tools = None
        if host.app.exists():
            receipt, expected = install.app_receipt(host.app, host.state)
            if archived_receipt and runtime.file_stat(receipt):
                raise Problem(DRIFT)
            recorded = release.regular(archived_receipt or receipt).read_bytes()
            if not install.registration_matches(host.app, recorded, expected):
                raise Problem(UNOWNED)
            tools = (install.executable('lsregister', install.LSREGISTER, 'LSREGISTER_BIN'),
                     receipt, local.stamp(receipt))
            changes.insert(0, '撤销专用 Chrome 应用登记')
    else:
        try:
            tools = install.installed_tools(Path.home().resolve())
        except runtime.SetupError:
            raise Problem(hosts.installation(host, False)[3]) from None
        changes = ['补齐 ' + p.name for p in paths if not p.exists()]
        if host.entry.exists() and host.entry.read_bytes() != install.entry_script(
                install.release_path(host.state, host.entry, host.config, tools, host.name, host.external())[0], host.config):
            changes.append('更新专用运行脚本和工具路径')
        if host.app.exists() and not host.registered():
            changes.append('重新登记 Chrome 入口')
        if any(p.exists() and (not os.access(p, os.X_OK) or p.stat().st_mode & 0o022) for p in paths[:2]):
            changes.append('恢复命令权限')
    watched = paths + [host.owner, host.config, host.app / 'Contents/MacOS/launch', host.app / 'Contents/Info.plist']
    return changes, (host, tools, paths, [local.stamp(p) for p in watched])


def preview(kind, name, remove):
    if kind == 'reservation':
        return local.reservation_plan(environments.managed(Path.home().resolve(), name))
    if kind == 'project':
        current = version()
        if not current:
            raise Problem('源码工作区不自动升级。请从正式版 asvm 入口检查更新。')
        data = release.latest()
        changes = [f"控制台 {current} → {data['version']}"] if release.number(data['version']) > release.number(current) else []
        return changes, (current, data)
    return (host_plan if kind == 'host' else vm_plan)(name, remove)


def retire(state, paths, *, separate=False, backup=None):
    backup = backup or Path(tempfile.mkdtemp(prefix='.removed-', dir=state))
    moved = []
    try:
        for i, path in enumerate(paths):
            if path.exists():
                target = backup / (f'{i}-{path.name}' if separate else path.name)
                path.rename(target)
                moved.append((path, target))
    except OSError:
        for path, target in reversed(moved):
            if not os.path.lexists(path):
                target.rename(path)
        raise


def remove_host(host, tools, paths, stamps):
    if not tools:
        return retire(host.state, paths)
    lsregister, receipt, _ = tools
    backup = Path(tempfile.mkdtemp(prefix='.removed-', dir=host.state))
    # A failed or interrupted unregister cannot leave an apparently valid receipt.
    receipt.rename(backup / receipt.name)
    try:
        subprocess.run([lsregister, '-u', str(host.app)], check=True, capture_output=True, timeout=15)
        _, (_, _, remaining, checked) = host_plan(host.name, True, backup / receipt.name)
        if remaining != paths or checked != stamps:
            raise Problem(DRIFT)
        retire(host.state, paths, backup=backup)
    except install.AppMismatch:
        raise
    except hosts.INVALID + (Problem, release.Error,):
        raise Problem('移除入口未完成，应用登记需复核。请检查现存文件并在维护中离线修复。') from None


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
        if kind in ('host', 'reservation'):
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
        if kind == 'reservation':
            retire(directory, paths, separate=True)
            return
        if kind == 'host':
            if remove:
                remove_host(*plan[1])
            else:
                install.publish_entry(home, host.entry, host.state, host.config, tools, name=name, external=host.external())
                install.write_file(host.launcher, install.launcher_script(host.entry), 0o700)
                install.publish_app(host.app, host.entry, host.state, tools, host.app.exists(), host.bundle)
                if not host.inspect() or not host.registered():
                    raise Problem('请重新检查入口并继续修复。')
        elif remove:
            retire(ctx['state_dir'], files)
        else:
            guest.sync_controls(ctx, owner)
