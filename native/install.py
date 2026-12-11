import argparse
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

from runtime import (CLASH_DIR, ListenerMissing, SetupError, add_environment_dirs, check_listener, check_proxy,
                     chrome_running, clean_path, contains, file_stat, home_dir, load_config, own_path, proxy_settings,
                     report_environment)


SOURCE = Path(__file__).resolve().parent
MARKER = '# agent-sandbox-vm local launcher'
BUNDLE = {
    'CFBundleIdentifier': 'net.example.claude-env.chrome', 'CFBundleName': 'Claude Chrome',
    'CFBundleDisplayName': 'Claude Chrome', 'CFBundleExecutable': 'launch',
    'CFBundlePackageType': 'APPL', 'CFBundleVersion': '1',
}
LSREGISTER = ('/System/Library/Frameworks/CoreServices.framework/Frameworks/'
              'LaunchServices.framework/Support/lsregister')


def existing_selection(entry, *, ignore_foreign=False):
    if not own_path(entry, directory=False):
        return None
    with entry.open('rb') as handle:
        shebang = handle.readline(64)
        marker = handle.readline(128)
        config = handle.readline(8192)
    if shebang != b'#!/bin/sh\n' or marker != (MARKER + '\n').encode() or not config.startswith(b'# '):
        if ignore_foreign:
            return None
        raise SetupError(f'同名命令不属于本工具：{entry}')
    try:
        selection = json.loads(config[2:])
        if isinstance(selection, str):
            return clean_path(selection)
    except (ValueError, UnicodeError):
        pass
    raise SetupError(f'无法识别已安装命令的配置路径：{entry}')


def select_config(home, previous):
    for private_file in (SOURCE / 'config.local.env', SOURCE.parent / 'config.local.env'):
        if file_stat(private_file):
            raise SetupError(f'请将私有配置移到本仓外，再用 CLAUDE_ENV_CONFIG 指定：{private_file}')
    explicit = os.environ.get('CLAUDE_ENV_CONFIG')
    if explicit:
        return clean_path(os.path.abspath(explicit))
    if previous is not None:
        return previous
    candidates = (home / '.config/claude-env-kit/config.env',
                  SOURCE.parent.parent / 'claude-env-kit/config.local.env')
    candidates = [path for path in candidates if file_stat(path) is not None]
    if len(candidates) > 1:
        paths = '\n'.join(f'  {path}' for path in candidates)
        raise SetupError(f'找到多份配置，请通过 CLAUDE_ENV_CONFIG 选择：\n{paths}')
    return candidates[0] if candidates else None


def inspect_app(app, home):
    if own_path(home_dir(app, home), directory=True) is None:
        return False
    home_dir(app / 'Contents/MacOS', home)
    info = app / 'Contents/Info.plist'
    launch = app / 'Contents/MacOS/launch'
    if own_path(info, directory=False) and own_path(launch, directory=False):
        try:
            data = plistlib.loads(info.read_bytes())
            if isinstance(data, dict) and all(data.get(key) == BUNDLE[key] for key in
                                            ('CFBundleIdentifier', 'CFBundleExecutable', 'CFBundlePackageType')):
                return True
        except (ValueError, plistlib.InvalidFileException):
            pass
    raise SetupError(f'同名应用不属于本工具或结构不完整：{app}')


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
    claude = next((item for item in (home / '.local/bin/claude',
                                   home / 'DevTools/cli/claude-code/bin/claude') if shutil.which(item)), None)
    return {
        'chrome': str(chrome), 'claude': executable('claude', claude, 'CLAUDE_BIN'),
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


def publish_entry(home, entry, state, config, tools):
    settings = json.dumps({'config': str(config), 'tools': tools}, sort_keys=True).encode() + b'\n'
    runtime = (SOURCE / 'runtime.py').read_bytes()
    version = sha256(settings + runtime).hexdigest()
    release = private_dir(state / 'releases' / version, home)
    release.mkdir(parents=True, mode=0o700, exist_ok=True)
    write_file(release / 'runtime.py', runtime, 0o600)
    write_file(release / 'settings.json', settings, 0o600)
    entry.parent.mkdir(parents=True, mode=0o700, exist_ok=True)
    command = shlex.join([sys.executable, '-I', '-B', str(release / 'runtime.py'), str(release / 'settings.json')])
    script = f'#!/bin/sh\n{MARKER}\n# {json.dumps(str(config))}\nexec {command} "$@"\n'
    write_file(entry, script.encode(), 0o700)


def publish_app(app, entry, state, tools, exists):
    launch = f'''#!/bin/sh
if [ "$#" -eq 1 ] && [ "$1" = --register-only ]; then exit 0; fi
unset CLAUDE_ENV_CONFIG
exec {shlex.quote(str(entry))} chrome open "$@"
'''.encode()
    if exists:
        write_file(app / 'Contents/MacOS/launch', launch, 0o700)
    else:
        app.parent.mkdir(parents=True, mode=0o700, exist_ok=True)
        with tempfile.TemporaryDirectory(prefix='.claude-chrome-', dir=app.parent) as directory:
            bundle = Path(directory) / app.name
            (bundle / 'Contents/MacOS').mkdir(parents=True)
            write_file(bundle / 'Contents/Info.plist', plistlib.dumps(BUNDLE), 0o644)
            write_file(bundle / 'Contents/MacOS/launch', launch, 0o700)
            if file_stat(app) is not None:
                raise SetupError(f'应用在安装期间出现，请检查归属后重试：{app}')
            bundle.rename(app)

    app_stat = app.stat()
    launcher_stat = (app / 'Contents/MacOS/launch').stat()
    key = sha256(os.fsencode(app)).hexdigest()
    receipt = state / f'registered-{key}'
    registration = (f'{app_stat.st_dev}:{app_stat.st_ino}:{launcher_stat.st_ino}\n'.encode()
                    + sha256(launch + (app / 'Contents/Info.plist').read_bytes()).hexdigest().encode())
    if own_path(receipt, directory=False) and receipt.read_bytes() == registration:
        return
    for args in ([tools['lsregister'], '-f', str(app)],
                 [tools['open'], '-n', '-g', '-W', str(app), '--args', '--register-only']):
        try:
            result = subprocess.run(args, capture_output=True, timeout=25)
            if result.returncode != 0:
                raise SetupError('应用入口已发布，LaunchServices 登记未完成。请重跑 ./setup local')
        except (OSError, subprocess.SubprocessError):
            raise SetupError('应用入口已发布，LaunchServices 登记未完成。请重跑 ./setup local') from None
    write_file(receipt, registration, 0o600)


def prompt(message):
    try:
        return input(message).strip()
    except EOFError:
        raise SetupError('已暂停。可重跑 ./setup local 继续') from None


def create_config(home):
    print('在 Clash Verge 的「订阅」导入已有授权配置，并在所用配置中准备独立的 127.0.0.1 HTTP/mixed 监听。')
    port, expected = proxy_settings(prompt('专用代理端口：'), prompt('本人预期的出口 IPv4：'))
    directory = private_dir(home / '.config/claude-env-kit', home)
    directory.mkdir(parents=True, mode=0o700, exist_ok=True)
    config = directory / 'config.env'
    try:
        write_file(config, f'LOCAL_PROXY_PORT={port}\nEXPECTED_EXIT_IP={expected}\n'.encode(), 0o600, exclusive=True)
    except FileExistsError:
        raise SetupError('配置在准备期间已创建，请重跑 ./setup local') from None
    print(f'已保存本机配置：{config}', flush=True)
    return config


def network_command(command):
    try:
        result = subprocess.run(command, capture_output=True, encoding='utf-8',
                                timeout=None if '--apply' in command else 60)
        if result.returncode:
            message = result.stderr.strip()
            if message and len(message) <= 1024 and len(message.splitlines()) == 1:
                raise SetupError(message)
        data = json.loads(result.stdout) if not result.returncode else None
        if isinstance(data, dict):
            return data
    except (ValueError, OSError, subprocess.SubprocessError):
        pass
    raise SetupError('未完成普通监听配置，请检查 Clash 当前订阅、代理组及本地校验缓存')


def offer_listener(home, state, port, tools):
    if prompt('是否为已有普通代理组预览专用监听配置？[y/N] ').lower() != 'y':
        return False
    group = prompt('当前 Clash 订阅中的普通代理组名称：')
    if not group:
        return False
    backup = private_dir(state / 'network-backups', home)
    command = [sys.executable, '-I', '-B', str(SOURCE / 'network_setup.py'), '--json',
               '--port', str(port), f'--group={group}', '--mihomo', tools['mihomo'],
               '--clash-dir', str(home / CLASH_DIR), '--backup-dir', str(backup), '--ruby', tools['ruby']]
    try:
        plan = network_command(command)
        changes = plan.get('changed')
        relaunch = plan.get('requires_relaunch')
        fingerprint = plan.get('preview_digest')
        if not isinstance(changes, bool) or not isinstance(relaunch, bool) or (changes and not isinstance(fingerprint, str)):
            raise SetupError('无法识别普通监听配置的预览结果')
        if plan.get('summary'):
            print(plan['summary'], flush=True)
        if changes:
            print('此操作修改共用 Clash 配置。请在可以中断相关网络的维护时间继续。')
            if relaunch:
                print('请先手动退出 Clash Verge，写入后再自行打开。')
            if prompt('确认进入维护时间并应用上述变更？[y/N] ').lower() != 'y':
                return False
            result = network_command([*command, '--apply', f'--expect={fingerprint}'])
            if result.get('summary'):
                print(result['summary'], flush=True)
            if relaunch:
                print('请手动重新打开 Clash Verge。')
        print('请在 Clash Verge 重新载入当前订阅配置。')
        return True
    except SetupError as error:
        print(f'待处理：{error}', file=sys.stderr)
        return False


def verify_network(home, state, port, expected, tools):
    guidance = ('请在 Clash Verge 的「订阅」导入已有授权配置，在所用配置中启用对应的 '
                '127.0.0.1 HTTP/mixed 监听。如启用了 TUN，请在 Clash Verge 按提示授权；'
                'macOS 如阻止授权，请在「系统设置」的「隐私与安全性」确认提示。')
    listener_prepared = False
    while True:
        try:
            check_listener(home, port, tools['ruby'])
            check_proxy(port, expected, tools)
            return
        except SetupError as error:
            print(f'待处理：{error}\n{guidance}', file=sys.stderr)
            if isinstance(error, ListenerMissing) and sys.stdin.isatty() and not listener_prepared:
                listener_prepared = offer_listener(home, state, port, tools)
        except (OSError, subprocess.SubprocessError, UnicodeError):
            print(f'待处理：无法完成专用代理验证。\n{guidance}', file=sys.stderr)
        if not sys.stdin.isatty() or prompt('配置完成后输入 y 在本命令内重试，回车暂停：[y/N] ').lower() != 'y':
            raise SetupError('专用代理验证未通过，完成配置后重跑 ./setup local')


def main():
    parser = argparse.ArgumentParser(prog='./setup local', allow_abbrev=False)
    parser.add_argument('--dry-run', action='store_true')
    doctor = parser.add_subparsers(dest='command').add_parser('doctor', allow_abbrev=False, help='只读检查本机环境')
    doctor.add_argument('--environment', action='store_true', required=True)
    add_environment_dirs(doctor)
    args = parser.parse_args()
    if os.geteuid() == 0:
        raise SetupError('请使用当前登录用户运行安装入口')
    os.umask(0o077)
    home = Path.home().resolve()
    state = home / 'DevTools/state/claude-env-kit'
    entry = home / 'DevTools/tools/claude-env-kit/bin/claude-env'
    if args.command == 'doctor':
        previous = None
        if not os.environ.get('CLAUDE_ENV_CONFIG'):
            home_dir(entry.parent, home)
            previous = existing_selection(entry, ignore_foreign=True)
    else:
        private_dir(state, home)
        private_dir(entry.parent, home)
        previous = existing_selection(entry)
    config = select_config(home, previous)
    if args.command == 'doctor' and config is None:
        raise SetupError('找不到本机配置，请用 CLAUDE_ENV_CONFIG 指定已有的私有配置')
    if config is not None:
        if contains(SOURCE.parent, config) or contains(SOURCE.parent, config.resolve()):
            raise SetupError('请将私有配置放在本仓外，再用 CLAUDE_ENV_CONFIG 指定')
        selected = load_config(config, home)
        (profile, app), port, expected = selected
        if contains(SOURCE.parent, profile) or contains(SOURCE.parent, app):
            raise SetupError('请将 Chrome 数据目录和应用入口设在本仓外')
        if args.command == 'doctor':
            tools = {'ps': executable('ps'), 'osascript': executable('osascript', '/usr/bin/osascript'),
                     'claude': shutil.which(os.environ.get('CLAUDE_BIN') or 'claude') or home / '.local/bin/claude'}
            report_environment(args, profile, app, port, tools, home)
            return
        app_exists = inspect_app(app, home)
        print(f'配置：{config}\n专用 Chrome 数据目录：{profile}\n专用代理：127.0.0.1:{port}', flush=True)
    else:
        app = home / 'Applications/Claude Chrome.app'
        app_exists = inspect_app(app, home)
        message = ('缺少本机配置。请参考 native/config.example.env 准备私有配置，'
                   '或用 CLAUDE_ENV_CONFIG 指向原 kit 配置，再重跑 ./setup local。')
        if not args.dry_run and not sys.stdin.isatty():
            raise SetupError(message)
        print(message, flush=True)
    print(f'命令入口：{entry}\n应用入口：{app}（{"沿用" if app_exists else "新建"}）', flush=True)

    dependencies = [sys.executable, '-I', '-B', str(SOURCE / 'dependencies.py')]
    if args.dry_run:
        dependencies.append('--dry-run')
    if subprocess.run(dependencies).returncode:
        raise SetupError('依赖准备未完成，请按提示处理后重跑同一命令')
    if args.dry_run:
        if config is not None:
            try:
                check_listener(home, port, executable('ruby'))
                print('Clash 生效配置包含独立监听。')
            except SetupError as error:
                print(f'待处理：{error}')
        print('预览完成。正式部署会验证监听和出口，必要时登记应用入口。')
        return

    if config is None:
        config = create_config(home)
        selected = load_config(config, home)
        (profile, app), port, expected = selected

    tools = installed_tools(home)
    verify_network(home, state, port, expected, tools)
    browser = chrome_running(tools['ps'], profile, port)

    state.mkdir(parents=True, mode=0o700, exist_ok=True)
    lock = state / '.install.lock'
    own_path(lock, directory=False)
    with os.fdopen(os.open(lock, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600), 'r+b') as handle:
        try:
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise SetupError('另一项本机安装正在执行，请等它结束后重跑') from None
        if existing_selection(entry) != previous or load_config(config, home) != selected:
            raise SetupError('本机安装或配置在预检后发生变化，请重跑 ./setup local')
        app_exists = inspect_app(app, home)
        publish_entry(home, entry, state, config, tools)
        publish_app(app, entry, state, tools, app_exists)

    print('本机入口已部署，专用代理出口已验证。系统防护由用户另行配置。')
    if browser == 'different':
        print('专用 Chrome 正在使用其他代理。要使配置生效，请关闭该实例再打开应用入口。')
    elif browser == 'matching':
        print('专用 Chrome 已在使用该监听。')
    print('账号状态请在首次使用时确认。')


if __name__ == '__main__':
    try:
        main()
    except SetupError as error:
        sys.exit(f'错误：{error}')
    except KeyboardInterrupt:
        sys.exit('已暂停，可重跑 ./setup local 继续。')
    except (OSError, ValueError, subprocess.SubprocessError):
        sys.exit('错误：本机预检或发布未完成，请检查路径、工具与权限后重跑 ./setup local。')
