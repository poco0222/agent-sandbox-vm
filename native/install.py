"""Shared publication and locking for managed host environments."""

from contextlib import contextmanager
import fcntl
from hashlib import sha256
import json
import os
from pathlib import Path
import plistlib
import shlex
import shutil
import stat
import subprocess
import sys
import tempfile

from . import dependencies as deps
from .runtime import SetupError, clean_path, file_stat, home_dir, own_path


SOURCE = Path(__file__).resolve().parent
MARKER = '# agent-sandbox-vm local launcher'
LSREGISTER = ('/System/Library/Frameworks/CoreServices.framework/Frameworks/'
              'LaunchServices.framework/Support/lsregister')


class AppMismatch(SetupError):
    def __init__(self):
        super().__init__('专用 Chrome 应用包与原安装不符。已保留原件，请先核对应用包内容和权限。')


def inspect_app(app, home, bundle):
    if own_path(home_dir(app, home), directory=True) is None:
        return False
    contents = app / 'Contents'
    macos = home_dir(contents / 'MacOS', home)
    info = contents / 'Info.plist'
    launch = macos / 'launch'
    # Published versions all use plistlib.dumps on the complete managed bundle.
    if (not own_path(info, False) or not own_path(launch, False)
            or set(app.iterdir()) != {contents} or set(contents.iterdir()) != {info, macos}
            or set(macos.iterdir()) != {launch} or info.read_bytes() != plistlib.dumps(bundle)):
        raise AppMismatch()
    return True


def executable(name, fallback=None, override=None):
    value = os.environ.get(override) if override else None
    if value:
        result = shutil.which(value)
    else:
        result = shutil.which(name) or (shutil.which(fallback) if fallback else None)
    if result is None:
        raise SetupError(f'找不到可执行工具：{name}')
    return str(clean_path(os.path.abspath(result)))


def installed_tools(home):
    system_apps = clean_path(os.environ.get('ASVM_APPLICATIONS_DIR', '/Applications'))
    roots = (home / 'Applications', system_apps)
    chrome = next((root / 'Google Chrome.app' for root in roots
                   if shutil.which(root / 'Google Chrome.app/Contents/MacOS/Google Chrome')), None)
    if not chrome:
        raise SetupError('未找到可执行的 Google Chrome.app')
    relative_mihomo = 'Clash Verge.app/Contents/MacOS/verge-mihomo'
    mihomo = next((root / relative_mihomo for root in roots if shutil.which(root / relative_mihomo)), None)
    if not mihomo:
        raise SetupError('未找到可执行的 Clash Verge.app')
    claude = deps.resolve_cli()
    if not claude:
        raise SetupError(f'需要官方 Claude Code {deps.CLI_VERSION}，请继续部署或修正 CLAUDE_BIN')
    return {
        'chrome': str(chrome), 'claude': str(clean_path(claude)),
        'claude_sha256': deps.DOWNLOADS[deps.CLI][1],
        'open': executable('open', '/usr/bin/open', 'OPEN_BIN'),
        'osascript': executable('osascript', '/usr/bin/osascript'),
        'lsregister': executable('lsregister', LSREGISTER, 'LSREGISTER_BIN'),
        'nc': executable('nc'), 'curl': executable('curl'), 'ruby': executable('ruby'), 'ps': executable('ps'),
        'mihomo': str(mihomo),
    }


def private_dir(path, home):
    info = own_path(home_dir(path, home), directory=True)
    if info and info.st_mode & 0o077:
        raise SetupError(f'安装目录权限过宽，请检查权限（0700）：{path}')
    return path


def write_file(path, content, mode, *, exclusive=False):
    info = own_path(path, directory=False)
    if not exclusive and info and path.read_bytes() == content and stat.S_IMODE(info.st_mode) == mode:
        return
    fd, temporary = tempfile.mkstemp(prefix='.local-publish-', dir=path.parent)
    try:
        with os.fdopen(fd, 'wb') as handle:
            os.fchmod(handle.fileno(), mode)
            handle.write(content)
        if exclusive:
            os.link(temporary, path)
        else:
            os.replace(temporary, path)
    finally:
        if os.path.lexists(temporary):
            os.unlink(temporary)


def release_path(state, entry, config, tools, name, external=None):
    settings = {'config': str(config), 'tools': tools, 'name': name,
                'launcher': str(entry.with_name('claude-' + name))}
    links = (SOURCE / 'links.py').read_bytes()
    if external:
        settings['external'] = external
    settings = json.dumps(settings, sort_keys=True).encode() + b'\n'
    runtime = (SOURCE / 'runtime.py').read_bytes()
    version = sha256(settings + runtime + links).hexdigest()
    return state / 'releases' / version, settings, runtime, links


def publish_entry(home, entry, state, config, tools, *, name, external=None):
    path, settings, runtime, links = release_path(state, entry, config, tools, name, external)
    release = private_dir(path, home)
    release.mkdir(parents=True, mode=0o700, exist_ok=True)
    write_file(release / 'links.py', links, 0o600)
    helpers = private_dir(release / 'terminal-tools', home)
    helpers.mkdir(mode=0o700, exist_ok=True)
    for tool in ('osascript', 'open'):
        write_file(helpers / tool, helper_script(release, tool), 0o700)
    write_file(release / 'runtime.py', runtime, 0o600)
    write_file(release / 'settings.json', settings, 0o600)
    entry.parent.mkdir(parents=True, mode=0o700, exist_ok=True)
    write_file(entry, entry_script(release, config), 0o700)


def helper_script(release, tool):
    cmd = shlex.join([sys.executable, '-I', '-B', str(release / 'links.py'), tool])
    return f'#!/bin/sh\nexec {cmd} "$@"\n'.encode()


def entry_script(release, config):
    command = shlex.join([sys.executable, '-I', '-B', str(release / 'runtime.py'), str(release / 'settings.json')])
    return f'#!/bin/sh\n{MARKER}\n# {json.dumps(str(config))}\nexec {command} "$@"\n'.encode()


def launcher_script(entry):
    return f'#!/bin/sh\nexec {shlex.quote(str(entry))} cc "$@"\n'.encode()


def app_script(entry):
    return f'''#!/bin/sh
if [ "$#" -eq 1 ] && [ "$1" = --register-only ]; then exit 0; fi
unset CLAUDE_ENV_CONFIG
exec {shlex.quote(str(entry))} chrome open "$@"
'''.encode()


def app_receipt(app, state):
    launch = app / 'Contents/MacOS/launch'
    app_stat = app.stat()
    key = sha256(os.fsencode(app)).hexdigest()
    # macOS may renumber devices on reboot. Bind to the bundle's creation time instead.
    identity = app_stat.st_dev
    if hasattr(app_stat, 'st_birthtime') and app_stat.st_dev == state.stat().st_dev:
        identity = f'birth={app_stat.st_birthtime}'
    registration = (f'{identity}:{app_stat.st_ino}:{launch.stat().st_ino}\n'.encode()
                    + sha256(launch.read_bytes() + (app / 'Contents/Info.plist').read_bytes()).hexdigest().encode())
    return state / f'registered-{key}', registration


def registration_matches(app, recorded, expected):
    if recorded == expected:
        return True
    # Legacy receipts must still match the original device until re-registration.
    return recorded == str(app.stat().st_dev).encode() + b':' + expected.split(b':', 1)[1]


def publish_app(app, entry, state, tools, exists, metadata):
    launch = app_script(entry)
    executable = app / 'Contents/MacOS/launch'

    def verify():
        if not inspect_app(app, Path.home().resolve(), metadata) or executable.read_bytes() != launch:
            raise AppMismatch()
        return app_receipt(app, state)

    if exists:
        verify()
        write_file(executable, launch, 0o700)
    else:
        app.parent.mkdir(parents=True, mode=0o700, exist_ok=True)
        with tempfile.TemporaryDirectory(prefix='.claude-chrome-', dir=app.parent) as directory:
            bundle = Path(directory) / app.name
            (bundle / 'Contents/MacOS').mkdir(parents=True)
            write_file(bundle / 'Contents/Info.plist', plistlib.dumps(metadata), 0o644)
            write_file(bundle / 'Contents/MacOS/launch', launch, 0o700)
            if file_stat(app) is not None:
                raise SetupError(f'应用在安装期间出现，请检查归属后重试：{app}')
            bundle.rename(app)

    receipt, registration = verify()
    if own_path(receipt, directory=False) and receipt.read_bytes() == registration:
        return
    for args in ([tools['lsregister'], '-f', str(app)],
                 [tools['open'], '-n', '-g', '-W', str(app), '--args', '--register-only']):
        try:
            result = subprocess.run(args, capture_output=True, timeout=25)
            if result.returncode != 0:
                raise SetupError('应用入口已发布，LaunchServices 登记未完成。请在网页中继续部署')
        except (OSError, subprocess.SubprocessError):
            raise SetupError('应用入口已发布，LaunchServices 登记未完成。请在网页中继续部署') from None
        if verify() != (receipt, registration):
            raise AppMismatch()
    write_file(receipt, registration, 0o600)


@contextmanager
def install_lock(state):
    state.mkdir(parents=True, mode=0o700, exist_ok=True)
    lock = state / '.install.lock'
    own_path(lock, directory=False)
    with os.fdopen(os.open(lock, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600), 'r+b') as handle:
        try:
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise SetupError('另一项本机安装正在执行，请等它结束后重跑') from None
        yield
