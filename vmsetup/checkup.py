"""Local inventory and journaled, reversible moves of explicitly allowed data."""
from contextlib import contextmanager
import ctypes
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import secrets
import stat
import sys
import time

from native import environments, install, runtime
from . import engine, hosts, local, release

Problem = hosts.Problem
DRIFT = '目标或使用状态已变化，未继续操作。请重新体检并预览。'
UNSAFE = '无法确认归属、权限或目录边界。请在 Finder 核对原资料，勿直接删除。'
CACHES = {'stats': ('stats-cache.json', '统计缓存'), 'notes': ('cache/changelog.md', '版本说明缓存')}
LABELS = {**{k: v for k, (_, v) in CACHES.items()}, 'profile': '专用 Chrome 资料', 'account': '专用命令资料'}
SOURCES = ('.zshenv', '.zprofile', '.zshrc', '.zlogin', '.bash_profile', '.bashrc', '.profile',
           '.config/fish/config.fish')
PROXY = re.compile(r'(?i)^(?:https?|all|no|ftp|socks)_proxy$')
API = re.compile(r'(?i)^(?:anthropic_.+|claude_.+|openai_.+|aws_.+|google_application_credentials|azure_.+)$')
ASSIGN = re.compile(rb'(?m)^\s*(?:(?:export|typeset\s+-x|set\s+-[a-z]*x[a-z]*)\s+)?([A-Za-z_][A-Za-z0-9_]*)(?:\s*=|[ \t]+)')
PRIVACY = '仅核对文件名及变量类别。动态导入、系统环境和 IDE 设置请本人核对。'


def categories(keys):
    return ''.join('1' if any(pattern.fullmatch(k) for k in keys) else '0' for pattern in (PROXY, API))


def row(title, state, detail):
    return dict(title=title, state=state, detail=detail)


def source_flags(path):
    if release.regular(path).stat().st_size > 256 * 1024:
        raise ValueError
    with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), 'rb') as f:
        info = os.fstat(f.fileno())
        if not stat.S_ISREG(info.st_mode) or info != path.lstat() or info.st_nlink != 1 or info.st_uid != os.getuid():
            raise ValueError
        keys = [key.decode('ascii') for key in ASSIGN.findall(f.read(262144))]
    return categories(keys)


def parents(path):
    home = Path.home().resolve()
    if path.parent != home:
        runtime.home_dir(path.parent, home)
    for p in path.parents:
        info = p.lstat()
        if info.st_uid != os.getuid() or info.st_mode & 0o022:
            raise Problem(UNSAFE)
        if p == home:
            break
    return path.parent.stat().st_ino


def mark(path):
    """Fingerprint names and metadata, never read browser or account file contents."""
    parents(path)
    if not os.path.lexists(path):
        return None
    result = sha256()
    device = path.parent.stat().st_dev
    def walk(p):
        info = p.lstat()
        if (info.st_uid != os.getuid() or info.st_dev != device or info.st_mode & 0o022
                or not (stat.S_ISDIR(info.st_mode) or stat.S_ISREG(info.st_mode) and info.st_nlink == 1)):
            raise Problem(UNSAFE)
        if p != path and p.name.lower() in ('.git', '.claude', '.mcp.json', 'skills', 'projects'):
            raise Problem(UNSAFE)
        result.update(repr((str(p.relative_to(path)), info.st_mode, info.st_ino,
                            info.st_size, info.st_mtime_ns)).encode())
        if stat.S_ISDIR(info.st_mode):
            for child in sorted(p.iterdir()):
                walk(child)
    walk(path)
    return result.hexdigest()


def inventory(flags):
    home = Path.home().resolve()
    items = []
    for name in local.deps.DOWNLOADS:
        if name == local.deps.CLI:
            cli = local.deps.resolve_cli()
            detail = hosts.cli_source(cli) if cli else local.deps.cli_conflict() or (
                f'可在主机部署中确认安装官方 Claude Code {local.deps.CLI_VERSION}。原装 NY 不受管。')
            items.append(row(name, 'found' if cli else 'missing', detail))
        else:
            present = local.deps.installed(name)
            items.append(row(name, 'found' if present else 'missing',
                             '已找到可执行文件，未启动或验证账号。' if present else '可在主机隔离向导中准备应用。'))
    for title, names, detail in (
        ('历史 Claude Code 配置', ['.claude', '.claude.json'], '旧账号或设置可能仍有效。建议保留，使用新入口。'),
        ('Claude Desktop', ['Applications/Claude.app', 'Library/Application Support/Claude', 'Library/Caches/com.anthropic.claudefordesktop'],
         '与命令端分开管理。需要切换时在 Desktop 内自行退出，重开后检查账号。'),
        ('第三方工具与配置', ['.cc-switch', '.claude-code-router', '.config/claude-code-router',
          '.config/claude-env-kit', '.config/claude-env-ny', '.config/claude', '.claude/settings.json'],
         '在原工具核对自动切换、代理和 API 设置。先导出备份，停用不需要的注入，再重开终端。'),
        ('自定义内容', ['.claude/skills', '.claude/projects', '.claude/plugins', '.mcp.json'],
         '保留项目、Skills、插件、MCP 和自定义配置。项目级设置需在对应项目内另行核对。')):
        try:
            present = any(os.path.lexists(runtime.home_dir((home / p).parent, home) / Path(p).name)
                          if (home / p).parent != home else os.path.lexists(home / p) for p in names)
            if title == 'Claude Desktop':
                present |= os.path.lexists(Path(os.environ.get('ASVM_APPLICATIONS_DIR', '/Applications')) / 'Claude.app')
            items.append(row(title, 'found' if present else 'absent', detail))
        except hosts.INVALID:
            items.append(row(title, 'unknown', UNSAFE))
    for i, title in enumerate(('代理变量', 'API 与账号变量')):
        items.append(row('启动终端 · ' + title, 'unknown' if flags is None else 'found' if flags[i]=='1' else 'absent',
                         '仅代表最近一次打开控制台的进程。检查终端、IDE 和登录项，重开终端后再运行 asvm。'))
    for source in SOURCES:
        try:
            path = home / source
            parents(path)
            bits = source_flags(path)
            labels = [label for bit, label in zip(bits, ('代理变量', 'API 与账号变量')) if bit == '1']
            items.append(row(source, 'found' if labels else 'absent', ('、'.join(labels) + '。' if labels else '') + PRIVACY))
        except FileNotFoundError:
            continue
        except hosts.INVALID + (Problem, release.Error):
            items.append(row(source, 'unknown', PRIVACY))
    for title, folder in (('历史命令目录', home / '.claude'), ('普通 Chrome 资料', home / 'Library/Application Support/Google/Chrome'),
                          ('部署目录', home / 'DevTools/state/claude-env-kit')):
        try:
            parents(folder)
            st = runtime.own_path(folder, True)
            state = 'absent' if not st else 'review' if st.st_mode & 0o077 else 'found'
            items.append(row(title, state, '仅核对占用与目录权限。已有目录不共用，权限过宽时请在 Finder 核对共享设置。'))
        except FileNotFoundError:
            items.append(row(title, 'absent', '未创建。'))
        except hosts.INVALID + (Problem,):
            items.append(row(title, 'unknown', UNSAFE))
    items.append(row('系统钥匙串与旧登录', 'manual', '请本人打开“钥匙串访问”搜索 Claude，核对归属，勿展示密码。需要退出时先在原应用注销，再重开核对。体检和重置均不会读取或更改钥匙串。'))
    return items


def target(name, recovering=False):
    home = Path.home().resolve()
    if not name:
        return home / '.claude', None, None
    host = environments.managed(home, name)
    if not host.inspect() or not host.ownership() or not host.registered():
        raise Problem(UNSAFE)
    profile, account, _, port, *_ = host.data()
    for p in (account, profile):
        parents(p)
        if recovering and not os.path.lexists(p):
            continue
        if not runtime.own_path(p, True) or p.stat().st_mode & 0o077:
            raise Problem(UNSAFE)
    for other in environments.discover(home):
        if other != host and runtime.file_stat(other.config):
            for path in other.data()[:2]:
                if any(runtime.contains(p, path) or runtime.contains(path, p) for p in (account, profile)):
                    raise Problem(UNSAFE)
    for _, paths in hosts.legacy_reservations(home):
        if any(runtime.contains(p, path) or runtime.contains(path, p) for p in (account, profile) for path in paths):
            raise Problem(UNSAFE)
    return account, profile, (port, *(local.stamp(p) for p in (host.config, host.owner, host.entry, host.launcher)))


def idle(profile, identity):
    rows = runtime.user_processes('/bin/ps')
    for pid, proc in rows:
        if Path(proc).name == 'node':
            argv = runtime.process_start(pid) or []
            proc = argv[1] if len(argv) > 1 else ''
        if re.search(r'(^|/)(claude(/versions/[^/]+)?|claude-code(/cli\.js)?|claude desktop)( |$)', proc, re.I):
            raise Problem('请先退出 Claude Code 和 Desktop，再重新体检。')
    if profile and (runtime.chrome_running('/bin/ps', profile, identity[0]) != 'stopped'
                    or any(os.path.lexists(profile / ('Singleton' + part)) for part in ('Lock', 'Cookie', 'Socket'))):
        raise Problem('请完全退出该专用 Chrome，再重新体检。')


def paths(account, profile):
    result = {key: account / sub for key, (sub, _) in CACHES.items()}
    if profile:
        result.update(account=account, profile=profile)
    return result


def safe_cache(path):
    try:
        parents(path)
        if os.path.lexists(path.parent / '.git'):
            raise Problem(UNSAFE)
        if not runtime.own_path(path, False):
            return None
        return mark(path)
    except FileNotFoundError:
        return None


def selection(account, profile, locations):
    # Preserve custom command data in place. Only rotate an empty or cache-only root.
    if not runtime.webrtc(profile) or os.path.lexists(account / '.git'):
        raise Problem(UNSAFE)
    pure = all(p.name in ('stats-cache.json', 'cache') for p in account.iterdir())
    if pure and runtime.own_path(account / 'cache', True):
        pure = all(p.name == 'changelog.md' for p in (account / 'cache').iterdir())
    caches = [k for k in CACHES if safe_cache(locations[k])]
    return ['account', 'profile'] if pure else ['profile', *caches]


def scope(host):
    roots = runtime.isolated_paths(Path.home().resolve(), host.name)[:2]
    return tuple(local.stamp(p) for p in (host.owner, host.config, host.entry, host.launcher, *roots))


def store_root():
    home, root = local.paths()
    return install.private_dir(root / 'backups', home)


def record(folder):
    path = folder / 'record.json'
    with os.fdopen(engine._open_private(path, os.O_RDONLY), 'rb') as f:
        data = json.loads(f.read(8192))
    if data['name']:
        engine._env(data['name'])
    if (not data['old'] or data['old'].keys() != data['new'].keys()
            or not data['old'].keys() <= (LABELS.keys() if data['name'] else CACHES.keys())
            or 'account' in data['old'] and data['old'].keys() & CACHES.keys()
            or data['phase'] not in ('moving','saved','restoring','restored')):
        raise Problem(UNSAFE)
    return data


def backups():
    root = store_root()
    if not root.exists():
        return []
    rows = []
    for folder in sorted(root.iterdir(), reverse=True):
        if not re.fullmatch('[0-9]{10}-[0-9a-f]{16}', folder.name):
            continue
        install.private_dir(folder, Path.home().resolve())
        if not os.path.lexists(folder / 'record.json'):
            continue
        data = record(folder)
        if data['phase'] != 'restored':
            rows.append(dict(id=folder.name, name=data['name'], date=int(folder.name[:10]),
                             pending=data['phase'] != 'saved', labels=[LABELS[k] for k in data['old']]))
    return rows


def scan(flags):
    result = {'items': inventory(flags), 'caches': [], 'managed': [], 'backups': []}
    signatures = {}
    try:
        result['backups'] = backups()
        uncertain = False
        for host in environments.discover(Path.home().resolve()):
            if host.kind != 'managed':
                continue
            try:
                if not host.inspect() or not host.registered() or not host.ownership():
                    raise Problem(UNSAFE)
                for folder in runtime.isolated_paths(Path.home().resolve(), host.name)[:2]:
                    if not runtime.own_path(folder, True):
                        raise Problem(UNSAFE)
                signatures['managed', host.name] = scope(host)
                result['managed'].append(host.name)
            except hosts.INVALID + (Problem,):
                uncertain = True
        result['items'].append(row('受管 Chrome 与账号目录', 'review' if uncertain else
            'pass' if result['managed'] else 'na', '核对受管入口、目录权限和资料独立性。未就绪的环境请先到主机隔离详情检查。'))
        for key, (relative, label) in CACHES.items():
            try:
                p = Path.home().resolve() / '.claude' / relative
                if safe_cache(p):
                    signatures[key] = (parents(p), mark(p))
                    result['caches'].append(dict(id=key, title=label))
                    result['items'].append(row(label, 'found', '可移入私有备份。再次使用原工具时缓存可能重新生成。'))
            except hosts.INVALID + (Problem,):
                result['items'].append(row(label, 'unknown', UNSAFE))
    except hosts.INVALID + (Problem,):
        result['items'].append(row('备份或环境目录', 'unknown', UNSAFE))
    return result, signatures


def plan(scan_data, action, name, selected, backup):
    report, signatures = scan_data
    if action == 'restore':
        item = next((b for b in report['backups'] if b['id'] == backup), None)
        if not item or name or selected:
            raise Problem(DRIFT)
        name = item['name']
        folder = store_root() / backup
        install.private_dir(folder, Path.home().resolve())
        data = record(folder)
        if data['name'] != name or data['phase'] == 'restored':
            raise Problem(DRIFT)
        keys = list(data['old'])
    elif action == 'reset' and name in report['managed'] and not selected and not backup:
        data = None
    elif (action == 'cache' and not name and not backup and selected and len(set(selected)) == len(selected)
          and set(selected) <= signatures.keys()):
        keys = selected
        data = None
    else:
        raise Problem(DRIFT)
    if any(item['pending'] and item['id'] != backup for item in report['backups']):
        raise Problem('请先恢复中断的备份。')
    account, profile, identity = target(name, bool(data))
    if data and data['owner'] != sha256(repr(identity).encode()).hexdigest():
        raise Problem(UNSAFE)
    idle(profile, identity)
    locations = paths(account, profile)
    if action == 'reset':
        if signatures['managed', name] != scope(environments.managed(Path.home().resolve(), name)):
            raise Problem(DRIFT)
        keys = selection(account, profile, locations)
    elif action == 'cache' and os.path.lexists(account / '.git'):
        raise Problem(UNSAFE)
    state = {}
    for key in keys:
        path = locations[key]
        state[key] = (parents(path), mark(path))
        if action == 'cache' and signatures[key] != state[key]:
            raise Problem(DRIFT)
        if data:
            check_restore(folder, data, key, path)
    return name, state, identity, data


def save(folder, data, phase):
    data['phase'] = phase
    install.write_file(folder / 'record.json', json.dumps(data).encode(), 0o600)


@contextmanager
def parent_fd(path):
    home = Path.home().resolve()
    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
    fd = os.open(home, flags)
    try:
        for part in path.parent.relative_to(home).parts:
            child = os.open(part, flags, dir_fd=fd)
            os.close(fd)
            fd = child
        if os.fstat(fd).st_ino != parents(path):
            raise Problem(DRIFT)
        yield fd
    finally:
        os.close(fd)


def move(src, dst, expected):
    # Pin both parents. RENAME_EXCL refuses a destination created after preview.
    if sys.platform != 'darwin':
        raise Problem('仅支持 macOS。')
    with parent_fd(src) as source, parent_fd(dst) as destination:
        if (not expected or mark(src) != expected or os.path.lexists(dst)
                or src.lstat() != os.stat(src.name, dir_fd=source, follow_symlinks=False)):
            raise Problem(DRIFT)
        libc = ctypes.CDLL(None, use_errno=True)
        if libc.renameatx_np(source, os.fsencode(src.name), destination, os.fsencode(dst.name), 4):
            raise Problem('无法安全移入备份，请核对磁盘与权限。')
    if mark(dst) != expected:
        raise Problem(DRIFT)


def check_restore(folder, data, key, path):
    old, new = data['old'][key], data['new'][key]
    live, saved = mark(path), mark(folder / key)
    staged = mark(folder / ('new-' + key))
    if ((live, saved, staged) not in ((old, None, new), (None, old, new), (new, old, None))
            or data['phase'] == 'saved' and (live, saved, staged) != (new, old, None)):
        raise Problem('备份或当前资料已变化。请保留两份资料，在备份目录中手动核对，未覆盖新数据。')


def restore(folder, data, locations):
    for key in data['old']:
        check_restore(folder, data, key, locations[key])
    save(folder, data, 'restoring')
    for key, old in data['old'].items():
        path = locations[key]
        if os.path.lexists(folder / key):
            if data['new'][key] and os.path.lexists(path):
                move(path, folder / ('new-' + key), data['new'][key])
            move(folder / key, path, old)
        if mark(path) != old:
            raise Problem(DRIFT)
    save(folder, data, 'restored')


@contextmanager
def exclusive():
    home, root = local.paths()
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    directory = install.private_dir(root / 'web', home)
    directory.mkdir(parents=True, exist_ok=True, mode=0o700)
    with engine._instance_lock(directory, create=True) as acquired:
        if not acquired:
            raise Problem('主机部署或维护正在进行。')
        with install.install_lock(root):
            yield


def apply(scan_data, args, expected):
    with exclusive():
        if backups() != scan_data[0]['backups'] or plan(scan_data, *args) != expected:
            raise Problem(DRIFT)
        name, state, identity, data = expected
        account, profile, _ = target(name, bool(data))
        locations = paths(account, profile)
        root = store_root()
        if data:
            restore(root / args[3], data, locations)
            return
        root.mkdir(mode=0o700, exist_ok=True)
        folder = root / (str(int(time.time())) + '-' + secrets.token_hex(8))
        folder.mkdir(mode=0o700)
        data = dict(name=name, owner=sha256(repr(identity).encode()).hexdigest(),
                    old={k: v[1] for k,v in state.items()}, new={})
        for key in state:
            stage = folder / ('new-' + key)
            if key in ('profile', 'account'):
                stage.mkdir(mode=0o700)
                if key == 'profile':
                    runtime.webrtc(stage, seed=True)
            data['new'][key] = mark(stage)
        save(folder, data, 'moving')
        try:
            for key, (parent, old) in state.items():
                idle(profile, identity)
                path = locations[key]
                if parents(path) != parent:
                    raise Problem(DRIFT)
                move(path, folder / key, old)
                if data['new'][key]:
                    move(folder / ('new-' + key), path, data['new'][key])
            if any(mark(locations[k]) != v for k, v in data['new'].items()) or profile and not runtime.webrtc(profile):
                raise Problem('复查未通过。')
        except Exception:
            try:
                restore(folder, data, locations)
            except Exception:
                raise Problem('操作中断，请在备份列表中恢复。原始资料已保留。') from None
            raise Problem('复查或写入失败，已回滚。请重新体检。') from None
        save(folder, data, 'saved')
