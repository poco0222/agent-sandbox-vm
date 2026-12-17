"""Shared by the generated bootstrap and the installed Web updater. Standard library only."""
from contextlib import contextmanager
import fcntl
from hashlib import sha256
import io
import json
import os
from pathlib import Path
import platform
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import zipfile

CHANNEL = 'https://github.com/poco0222/agent-sandbox-vm/releases'
PACKAGE = 'asvm-macos-arm64.zip'
FILES = {
    'VERSION', 'LICENSE', 'launcher.py', 'bin/deploy.sh',
    'native/network_merge.rb', 'vmsetup/network_merge.rb', 'templates/lima/managed.yaml.tmpl',
    'templates/asvm.sh.tmpl',
    *('vmsetup/' + name + '.py' for name in
      '__init__ checkup acceptance browser_probe egress engine guest guest_assets hosts instances local network network_catalog network_probe web release maintenance'.split()),
    *('native/' + name + '.py' for name in 'dependencies environments install links network_setup runtime'.split()),
    *('host/' + name for name in
      'ctl.sh proxy-tunnel.sh open-claude-browser.sh status-panel.py status-panel.html guest-firefox-audit.py'.split()),
    *('templates/launchd/' + name + '.plist.tmpl' for name in ('agentspeed-key', 'vm', 'proxy-tunnel')),
    *('templates/guest/managed/' + name for name in
      'agentspeed-install.sh.tmpl apps-install.sh.tmpl firewall-boot.sh.tmpl firewall-check.sh.tmpl firewall.nft.tmpl network-install.sh.tmpl network.service'.split()),
    *('templates/guest/claude-review/' + name for name in
      '90-agentspeed.conf agentspeed-nnp-exec agentspeed-claude-projects.service claude-browser-session.sh mount-agentspeed-claude-projects.sh orca-serve.service'.split()),
}
PATH_LINE = 'export PATH="$HOME/DevTools/tools/asvm/bin:$PATH"'
LIMIT = 32 * 1024 * 1024


class Error(Exception):
    pass


def root():
    return Path.home().resolve() / 'DevTools/tools/asvm'


def directory(path):
    home = Path.home().resolve()
    current = home
    for part in path.relative_to(home).parts:
        current /= part
        current.mkdir(mode=0o700, exist_ok=True)
        st = current.lstat()
        if (not stat.S_ISDIR(st.st_mode) or st.st_uid != os.getuid()
                or st.st_mode & (0o077 if current == path else 0o022)):
            raise Error('安装目录归属或权限异常，请检查专用目录。')
    return path


def regular(path):
    s = path.lstat()
    if not stat.S_ISREG(s.st_mode) or s.st_uid != os.getuid() or s.st_nlink != 1 or s.st_mode & 0o022:
        raise Error('发现非本人独占的文件，操作已取消。')
    return path


@contextmanager
def lock(name):
    path = directory(root()) / name
    fd = os.open(path, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600)
    with os.fdopen(fd, 'r+b'):
        regular(path)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise Error('已有控制台或安装任务正在运行，请稍后重试。') from None
        yield


def number(value):
    if not isinstance(value, str) or not re.fullmatch(r'(0|[1-9][0-9]{0,7})(\.(0|[1-9][0-9]{0,7})){2}', value):
        raise Error('发行版本号无效。')
    return tuple(map(int, value.split('.')))


def fetch(suffix, limit):
    try:
        result = subprocess.run(['/usr/bin/curl', '-q', '-fsSL', '--proto', '=https', '--proto-redir', '=https',
                                 '--max-time', '90', '--max-filesize', str(limit), CHANNEL + suffix],
                                capture_output=True, check=True, timeout=95)
        if 0 < len(result.stdout) <= limit:
            return result.stdout
    except (OSError, subprocess.SubprocessError):
        pass
    raise Error('无法下载正式发行文件，请检查网络或确认版本已发布。')


def latest():
    try:
        data = json.loads(fetch('/latest/download/release.json', 4096))
        number(data['version'])
        if set(data) == {'version', 'sha256'} and re.fullmatch('[a-f0-9]{64}', data['sha256']):
            return data
    except (ValueError, TypeError, KeyError, RecursionError):
        pass
    raise Error('发行清单不完整，已取消升级。')


def script(version):
    number(version)
    return ('#!/bin/sh\n# asvm release ' + version + '\n'
            'exec /usr/bin/python3 -I -B "$HOME/DevTools/tools/asvm/releases/' + version +
            '/launcher.py" "$@"\n').encode()


def active():
    path = root() / 'bin/asvm'
    if not os.path.lexists(path):
        return None
    data = regular(path).read_bytes()
    match = re.match(rb'#!/bin/sh\n# asvm release ([0-9.]+)\n', data)
    if not match or data != script(match[1].decode()):
        raise Error('已有其他 asvm 命令，拒绝覆盖。')
    return match[1].decode()


RELEASE_DIRS = sorted({parent for name in FILES for parent in Path(name).parents},
                      key=lambda path: len(path.parts))


def managed_release(folder):
    allowed = set(RELEASE_DIRS) | {Path(name) for name in FILES}
    for relative in RELEASE_DIRS:
        path = folder / relative
        info = path.lstat()
        if (not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid()
                or info.st_mode & 0o022 or path.is_mount()):
            return False
        if any(child.relative_to(folder) not in allowed for child in path.iterdir()):
            return False
    for name in FILES:
        regular(folder / name)
    with (folder / 'VERSION').open('rb') as stream:
        return stream.read(32) == (folder.name + '\n').encode()


def prune(version):
    # Caller holds install.lock. Cleanup must never undo a successful switch.
    try:
        number(version)
        releases = directory(root() / 'releases')
        if active() != version or not managed_release(releases / version):
            return
        for folder in releases.iterdir():
            try:
                if number(folder.name) < number(version) and managed_release(folder):
                    # Never recursively remove unexpected files added after validation.
                    for name in FILES:
                        (folder / name).unlink()
                    for relative in reversed(RELEASE_DIRS):
                        (folder / relative).rmdir()
            except (Error, OSError):
                continue
    except (Error, OSError):
        pass


def publish(manifest, previous):
    version = manifest['version']
    if previous and number(version) <= number(previous):
        raise Error('只允许升级到更高版本。')
    number(version)
    raw = fetch('/download/v' + version + '/' + PACKAGE, LIMIT)
    if sha256(raw).hexdigest() != manifest['sha256']:
        raise Error('发行包 SHA-256 不匹配，原版本保持不变。')
    releases = directory(root() / 'releases')
    target = releases / version
    command = directory(root() / 'bin') / 'asvm'
    if active() != previous or os.path.lexists(target):
        raise Error('当前版本已变更或目标目录已占用，请重新检查。')
    with tempfile.TemporaryDirectory(dir=releases) as tmp:
        stage = Path(tmp) / 'stage'
        with zipfile.ZipFile(io.BytesIO(raw)) as bundle:
            if (set(bundle.namelist()) != FILES or len(bundle.infolist()) != len(FILES)
                    or sum(i.file_size for i in bundle.infolist()) > LIMIT):
                raise Error('发行包文件清单无效。')
            for item in bundle.infolist():
                if not stat.S_ISREG(item.external_attr >> 16) or item.filename != item.orig_filename:
                    raise Error('发行包包含未知文件类型。')
                path = stage / item.filename
                path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
                path.write_bytes(bundle.read(item))
                path.chmod(0o700 if item.filename.endswith('.sh') else 0o600)
        if (stage / 'VERSION').read_text().strip() != version:
            raise Error('发行包版本不匹配。')
        subprocess.run(['/usr/bin/python3', '-I', '-B', '-c',
                        'import sys; sys.path.insert(0, sys.argv[1]); import launcher; from vmsetup import web; '
                        'web.panel.render_page("check","console")', str(stage)],
                       check=True, capture_output=True, timeout=15)
        new = Path(tmp) / 'asvm'
        new.write_bytes(script(version))
        new.chmod(0o700)
        stage.rename(target)
        try:
            if active() != previous:
                raise Error('命令入口已改变。')
            if previous:
                os.replace(new, command)
            else:
                os.link(new, command)
                new.unlink()
        except BaseException:
            target.rename(stage)
            raise
    if previous:
        prune(version)


def install():
    if (platform.system(), platform.machine()) != ('Darwin', 'arm64') or sys.version_info < (3, 9) or not os.getuid():
        raise Error('请在 Apple Silicon Mac 上使用普通用户与 Python 3.9 或更高版本。')
    command = root() / 'bin/asvm'
    found = shutil.which('asvm')
    if found and Path(found).resolve() != command:
        raise Error('PATH 中已有其他 asvm。已保留原入口，请先自行确认命令名称冲突。')
    with lock('install.lock'):
        directory(root() / 'bin')
        directory(Path.home().resolve() / 'DevTools/state/asvm/envs')
        if not active():
            publish(latest(), None)
        if not found:
            profile = Path.home().resolve() / '.zprofile'
            if os.path.lexists(profile):
                regular(profile)
            with os.fdopen(os.open(profile, os.O_WRONLY | os.O_APPEND | os.O_CREAT | os.O_NOFOLLOW, 0o600), 'a') as out:
                if PATH_LINE not in profile.read_text().splitlines():
                    out.write('\n' + PATH_LINE + '\n')
    print('已安装。当前终端可运行 ' + PATH_LINE + '，以后在登录 zsh 中运行 asvm。', flush=True)
    os.execv(command, [str(command)])


if __name__ == '__main__':
    try:
        install()
    except Error as error:
        sys.exit(str(error))
    except Exception:
        sys.exit('安装未完成，请核对安装目录、发行包和 Python 环境后重试。')
