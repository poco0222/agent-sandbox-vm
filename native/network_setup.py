"""Preview and publish a profile-scoped Clash Verge loopback listener."""

from __future__ import annotations

import argparse
from contextlib import contextmanager
import ctypes
from dataclasses import dataclass
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import shutil
import socket
import stat
import subprocess
import sys
import tempfile

if __name__ == '__main__':
    sys.path.insert(0, str(Path(__file__).resolve().parent))

if __package__:
    from .runtime import CLASH_DIR, SetupError, clean_path, contains, home_dir, own_path
else:
    from runtime import CLASH_DIR, SetupError, clean_path, contains, home_dir, own_path


SOURCE = Path(__file__).resolve().parent
GEODATA = ('GeoSite.dat', 'geosite.dat', 'GeoIP.dat', 'geoip.dat', 'Country.mmdb',
           'country.mmdb', 'geoip.metadb', 'ASN.mmdb', 'GeoLite2-ASN.mmdb')
SANDBOX = '/usr/bin/sandbox-exec'
POLICY = '''(version 1)
(allow default)
(deny network*)
(deny file-read-data (subpath (param "CLASH_DIR")))
(deny file-write*)
(allow file-write* (subpath (param "STAGE")) (literal "/dev/null"))'''


def digest(data):
    return sha256(data).hexdigest() if data is not None else None


@dataclass(frozen=True)
class NetworkPlan:
    root: Path
    port: int
    group: str
    snapshots: tuple
    changes: tuple
    summary: str
    reuse_port: bool = False
    private_paths: tuple = ()
    new_listener_list: bool = False
    cloned: bool = False

    @property
    def changed(self):
        return bool(self.changes)

    @property
    def requires_relaunch(self):
        return len(self.changes) > 1 or any(path == 'profiles.yaml' for path, _ in self.changes)

    @property
    def preview_digest(self):
        payload = (str(self.root), self.port, self.group, self.snapshots, self.private_paths,
                   [(path, digest(data)) for path, data in self.changes])
        return digest(json.dumps(payload).encode())


@dataclass(frozen=True)
class NetworkResult:
    changed: bool
    backup: Path | None = None


def clash_root(path):
    path = home_dir(clean_path(os.fspath(path)), Path.home().resolve())
    if not own_path(path, directory=True) or not own_path(path / 'profiles', directory=True):
        raise SetupError('找不到 Clash Verge 配置目录，请先在 Clash Verge 导入并选择已有订阅')
    return path


def snapshot(path):
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except FileNotFoundError:
        return None, 0o600
    except OSError:
        raise SetupError(f'无法安全读取 Clash 文件：{path.name}') from None
    with os.fdopen(fd, 'rb') as file:
        info = os.fstat(file.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_nlink != 1:
            raise SetupError(f'Clash 文件类型或归属异常：{path.name}')
        limit = 64 * 1024 * 1024
        data = file.read(limit + 1)
        if len(data) > limit:
            raise SetupError('Clash 配置或缓存文件过大')
        return data, stat.S_IMODE(info.st_mode)


def check_snapshots(root, snapshots):
    clash_root(root)
    for relative, expected in snapshots:
        if digest(snapshot(root / relative)[0]) != expected:
            raise SetupError(f'Clash 文件在预览后发生变化，请重新预览：{Path(relative).name}')


def check_port(port):
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
            probe.bind(('127.0.0.1', port))
    except OSError:
        raise SetupError(f'127.0.0.1:{port} 无法绑定，请检查本机端口占用或选择其他端口') from None


def private_environment(stage):
    return {'HOME': str(stage), 'TMPDIR': str(stage), 'PATH': '/usr/bin:/bin', 'LANG': 'en_US.UTF-8'}


def offline_validate(root, stage, providers, mihomo):
    if not mihomo:
        raise SetupError('需要 Clash Verge 附带的 mihomo 执行离线校验')
    for reference in dict.fromkeys([*GEODATA, *providers]):
        path = Path(reference)
        if (not path.parts or path.is_absolute() or '..' in path.parts or '\\' in reference
                or str(path.parts[0]).casefold() in {'output', 'candidate.yaml', 'config.yaml', 'clash-verge.yaml',
                                                     'profiles.yaml', 'profiles', 'verge.yaml', 'dns_config.yaml'}):
            raise SetupError('provider 缓存路径须位于 Clash 配置目录内的独立缓存位置')
        if len(path.parts) > 1:
            home_dir(root / path.parent, root)
        source = root / path
        if not own_path(source, directory=False):
            continue
        data, _ = snapshot(source)
        if data is not None:
            dest = stage / path
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(data)
            dest.chmod(0o600)
    try:
        result = subprocess.run([SANDBOX, '-D', f'STAGE={stage}', '-D', f'CLASH_DIR={root}', '-p', POLICY,
                                 os.fspath(mihomo), '-t', '-d', str(stage), '-f', str(stage / 'candidate.yaml')],
                                cwd=stage, env=private_environment(stage), capture_output=True, timeout=30)
    except (OSError, subprocess.SubprocessError):
        raise SetupError('无法启动隔离的 mihomo -t 校验，请检查 Clash Verge 与 macOS sandbox-exec') from None
    if result.returncode:
        raise SetupError('mihomo -t 离线校验未通过，请检查 Clash 版本、订阅格式及本地 GeoData/provider 缓存')


def preview_network(clash_dir, port, group, *, ruby, mihomo):
    if type(port) is not int or not 1 <= port <= 65535:
        raise SetupError('专用端口须在 1–65535 之间')
    if not isinstance(group, str) or not group.strip() or re.search(r'[\x00-\x1f\x7f]', group):
        raise SetupError('请明确填写当前订阅中已有的代理组名')
    try:
        root = clash_root(clash_dir)
        with tempfile.TemporaryDirectory(prefix='asvm-clash-stage-') as temporary:
            stage = Path(temporary).resolve()
            ruby_path = shutil.which(ruby)
            if not ruby_path:
                raise SetupError('找不到用于读取 Clash 配置的 Ruby')
            process = subprocess.run([ruby_path, str(SOURCE / 'network_merge.rb'), str(root), str(stage),
                                      str(port), group], cwd=stage, env=private_environment(stage),
                                     capture_output=True, timeout=20)
            if process.returncode:
                message = process.stderr.decode('utf-8', 'replace').splitlines()
                if len(message) == 1 and message[0].startswith('ASVM: '):
                    raise SetupError(message[0][6:])
                raise SetupError('无法构建 Clash 候选，请检查订阅和扩展')
            metadata = json.loads(process.stdout)
            snapshots = tuple(sorted(metadata['snapshots'].items()))
            changes = tuple((path, (stage / 'output' / path).read_bytes()) for path in metadata['files'])
            if changes:
                check_port(port)
                offline_validate(root, stage, metadata['providers'], mihomo)
            check_snapshots(root, snapshots)
    except (OSError, subprocess.SubprocessError, ValueError):
        raise SetupError('无法读取或校验 Clash 配置，请检查文件归属与工具路径') from None

    endpoint = f'127.0.0.1:{port}（代理组 {group}）'
    if not changes:
        summary = f'磁盘配置已包含符合要求的监听 {endpoint}。'
    else:
        files = '、'.join(path for path, _ in changes)
        summary = f'将为当前订阅增加 mixed 监听 {endpoint}，已通过 mihomo -t 离线校验。拟写入 {files}。'
        if metadata['cloned']:
            summary += '当前订阅将使用共享扩展的独立副本，其他订阅继续使用原扩展。'
        if metadata['new_listener_list']:
            summary += '将新建本订阅的监听列表，今后上游新增监听需手动合并。'
        if any(path == 'profiles.yaml' for path, _ in changes):
            summary += '请在所选维护窗口手动完全退出 Clash Verge，确认写入后自行重新打开。'
        else:
            summary += '请在所选维护窗口确认写入，再在 Clash Verge 重新加载当前订阅的本地配置。'
    return NetworkPlan(root, port, group, snapshots, changes, summary,
                       new_listener_list=metadata['new_listener_list'], cloned=metadata['cloned'])


def require_verge_closed():
    result = subprocess.run(['/usr/bin/pgrep', '-x', 'clash-verge'], capture_output=True, timeout=4)
    if result.returncode != 1:
        raise SetupError('更新扩展引用前，请在维护窗口完全退出 Clash Verge')


def swap_paths(left, right):
    # macOS RENAME_SWAP retains the displaced file for verification before disposal.
    libc = ctypes.CDLL(None, use_errno=True)
    if libc.renamex_np(os.fsencode(left), os.fsencode(right), 0x00000002):
        error = ctypes.get_errno()
        raise OSError(error, os.strerror(error))


@contextmanager
def network_lock(root):
    # Use the original kit's lease so both installers serialize profile writes.
    lock = root / '.claude-env.lock'
    lock.mkdir(mode=0o700)
    try:
        yield
    finally:
        lock.rmdir()


def publish(path, data, expected, mode):
    fd, filename = tempfile.mkstemp(prefix='.asvm-listener-', dir=path.parent)
    temporary = Path(filename)
    keep_displaced = False
    try:
        with os.fdopen(fd, 'wb') as file:
            file.write(data)
            file.flush()
            os.fchmod(file.fileno(), mode)
            os.fsync(file.fileno())
        if expected is None:
            os.link(temporary, path)
        else:
            swap_paths(temporary, path)
            keep_displaced = True
            try:
                displaced = digest(snapshot(temporary)[0])
            except SetupError:
                displaced = None
            if displaced != expected:
                if digest(snapshot(path)[0]) == digest(data):
                    swap_paths(temporary, path)
                    keep_displaced = False
                if keep_displaced:
                    raise SetupError(f'Clash 文件在写入时被修改，保留换出文件：{temporary}')
                raise SetupError(f'Clash 文件在写入时被修改：{path.name}')
            keep_displaced = False
    finally:
        if not keep_displaced:
            temporary.unlink(missing_ok=True)
    return digest(data)


def write_backup(path, data):
    with os.fdopen(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600), 'wb') as file:
        file.write(data)
        file.flush()
        os.fsync(file.fileno())


def apply_network(plan, backup_dir, *, maintenance_confirmed=False):
    if not plan.changed:
        check_snapshots(plan.root, plan.snapshots)
        return NetworkResult(False)
    if maintenance_confirmed is not True:
        raise SetupError('请先预览并明确确认当前是可修改共享 Clash 配置的维护窗口')

    root = plan.root
    directory = home_dir(clean_path(os.fspath(backup_dir)), Path.home().resolve())
    if (contains(SOURCE.parent, directory) or contains(root, directory) or contains(directory, root) or
            any(os.path.lexists(path / '.git') for path in (directory, *directory.parents))):
        raise SetupError('Clash 备份须放在仓库和 Clash 配置目录之外的私有目录')
    before = dict(plan.snapshots)
    after = {path: digest(data) for path, data in plan.changes}
    backup = None
    applied = []
    try:
        check_snapshots(root, plan.snapshots)
        if not plan.reuse_port:
            check_port(plan.port)
        if plan.requires_relaunch:
            require_verge_closed()
        directory.mkdir(parents=True, mode=0o700, exist_ok=True)
        if own_path(directory, directory=True).st_mode & 0o077:
            raise SetupError('Clash 备份目录须为私有目录（0700）')
        with network_lock(root):
            check_snapshots(root, plan.snapshots)
            backup = Path(tempfile.mkdtemp(prefix='clash-listener-', dir=directory))
            originals = {}
            for relative, _ in plan.changes:
                data, mode = snapshot(root / relative)
                if digest(data) != before[relative]:
                    raise SetupError('Clash 配置已变化，请重新预览')
                originals[relative] = data, mode
                if data is not None:
                    target = backup / relative
                    target.parent.mkdir(parents=True, mode=0o700, exist_ok=True)
                    write_backup(target, data)
                    if digest(snapshot(target)[0]) != before[relative]:
                        raise SetupError('Clash 备份哈希校验失败')
            receipt = {path: {'before': before[path], 'after': after[path], 'mode': originals[path][1]}
                       for path, _ in plan.changes}
            manifest = backup / 'manifest.json'
            write_backup(manifest, json.dumps({'clash_dir': str(root), 'files': receipt}, indent=2).encode())
            try:
                for relative, data in plan.changes:
                    if plan.requires_relaunch:
                        require_verge_closed()
                    check_snapshots(root, ((path, after[path] if path in applied else checksum)
                                           for path, checksum in plan.snapshots))
                    mode = originals[relative][1]
                    publish(root / relative, data, before[relative], mode & 0o600 if relative in plan.private_paths else mode)
                    applied.append(relative)
                check_snapshots(root, ((path, after.get(path, checksum)) for path, checksum in plan.snapshots))
            except (OSError, SetupError, KeyboardInterrupt):
                try:
                    check_snapshots(root, ((path, after[path]) for path in applied))
                    for relative in reversed(applied):
                        path = root / relative
                        data, mode = originals[relative]
                        check_snapshots(root, ((relative, after[relative]),))
                        if data is None:
                            path.unlink()
                        else:
                            publish(path, data, after[relative], mode)
                except (OSError, SetupError):
                    raise SetupError(f'Clash 文件出现后续改动或恢复失败，保留现场。备份：{backup}') from None
                raise
    except (OSError, subprocess.SubprocessError, SetupError, KeyboardInterrupt) as error:
        summary = str(error) if isinstance(error, SetupError) else '无法完成 Clash 配置写入，请检查是否有其他操作正在执行'
        if backup is not None and str(backup) not in summary:
            summary += f'。备份：{backup}'
        raise SetupError(summary) from None
    return NetworkResult(True, backup)


def installed_mihomo(home):
    system = Path(os.environ.get('ASVM_APPLICATIONS_DIR', '/Applications'))
    for root in (home / 'Applications', system):
        binary = root / 'Clash Verge.app/Contents/MacOS/verge-mihomo'
        if shutil.which(binary):
            return binary
    return None


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument('--port', type=int, required=True)
    parser.add_argument('--group', required=True)
    parser.add_argument('--apply', action='store_true', help='写入已预览并确认维护窗口的候选')
    parser.add_argument('--expect', help='刚确认的预览校验值')
    parser.add_argument('--json', action='store_true')
    parser.add_argument('--clash-dir', type=Path)
    parser.add_argument('--backup-dir', type=Path)
    parser.add_argument('--ruby', default='/usr/bin/ruby')
    parser.add_argument('--mihomo', type=Path)
    args = parser.parse_args()
    home = Path.home().resolve()
    os.umask(0o077)
    try:
        plan = preview_network(args.clash_dir or home / CLASH_DIR, args.port, args.group,
                               ruby=args.ruby, mihomo=args.mihomo or installed_mihomo(home))
        output = {'changed': plan.changed, 'summary': plan.summary, 'requires_relaunch': plan.requires_relaunch,
                  'preview_digest': plan.preview_digest}
        if args.apply:
            if args.expect != plan.preview_digest:
                raise SetupError('预览校验值缺失或 Clash 配置已有变化，请重新预览并确认维护窗口')
            result = apply_network(plan, args.backup_dir or home / 'DevTools/state/claude-env-kit/clash-backups',
                                   maintenance_confirmed=True)
            output['backup'] = str(result.backup) if result.backup else None
            if result.changed:
                prompt = '请在所选维护窗口自行重新打开 Clash Verge。' if plan.requires_relaunch else '请在所选维护窗口重新加载当前订阅的本地配置。'
                output['summary'] = f'已写入磁盘。{prompt}备份：{result.backup}'
        print(json.dumps(output, ensure_ascii=False) if args.json else output['summary'])
        if not args.json and not args.apply:
            print(f'预览校验值 {plan.preview_digest}')
    except SetupError as error:
        print(error, file=sys.stderr)
        return 1
    return 0


if __name__ == '__main__':
    sys.exit(main())
