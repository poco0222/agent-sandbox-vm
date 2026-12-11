#!/usr/bin/env python3
import argparse
import ctypes
import errno
import ipaddress
import json
import os
from pathlib import Path
import re
import stat
import struct
import subprocess
import sys
import unicodedata
from urllib.parse import urlsplit


class SetupError(Exception):
    pass


class ListenerMissing(SetupError):
    pass


FIELDS = {'LOCAL_PROXY_PORT', 'EXPECTED_EXIT_IP', 'CHROME_DATA_DIR', 'CHROME_APP_DIR'}
LEGACY_FIELDS = {
    'RES_PROXY_HOST', 'RES_PROXY_PORT', 'RES_PROXY_USER', 'RES_PROXY_PASS', 'RES_PROXY_NAME',
    'RES_PROXY_IPV4', 'TRANSIT_GROUP_NAME', 'TRANSIT_PROXIES', 'TRANSIT_REGEX',
    'CLAUDE_GROUP_NAME', 'DEFAULT_PROXY_GROUP',
}
CLASH_DIR = 'Library/Application Support/io.github.clash-verge-rev.clash-verge-rev'


def file_stat(path):
    try:
        return path.lstat()
    except FileNotFoundError:
        return None


def own_path(path, directory):
    info = file_stat(path)
    kind = stat.S_ISDIR if directory else stat.S_ISREG
    if info and (not kind(info.st_mode) or info.st_uid != os.getuid() or
                 (not directory and info.st_nlink != 1)):
        raise SetupError(f'路径类型或归属不符：{path}')
    return info


def clean_path(value):
    path = Path(value)
    if not path.is_absolute() or '..' in path.parts or re.search(r'[\x00-\x1f\x7f]', value):
        raise SetupError('路径必须是无控制字符及上级目录跳转的绝对路径')
    return path


def home_dir(path, home):
    if home not in path.parents:
        raise SetupError(f'目录必须位于当前用户家目录内：{path}')
    item = home
    for part in path.relative_to(home).parts:
        item /= part
        if own_path(item, directory=True) is None:
            break
    return path


def path_key(path):
    return unicodedata.normalize('NFD', str(path)).casefold()


def contains(parent, child):
    return path_key(parent) == path_key(child) or path_key(child).startswith(path_key(parent) + '/')


def inside_bundle(path, home):
    return any(part.casefold().endswith('.app') for part in path.relative_to(home).parts)


def chrome_paths(values, home):
    google = home / 'Library/Application Support/Google'
    profile = home_dir(clean_path(values.get('CHROME_DATA_DIR') or str(google / 'Chrome-Claude')), home)
    apps = home_dir(clean_path(values.get('CHROME_APP_DIR') or str(home / 'Applications')), home)
    app = apps / 'Claude Chrome.app'
    protected = (google, *(home / name for name in ('Library', 'Library/Application Support',
                 'Applications', 'Desktop', 'Documents', 'Downloads', 'Projects', 'DevTools')))
    forbidden = (home / 'DevTools/state/claude-env-kit', home / 'DevTools/tools/claude-env-kit',
                 *(home / name for name in ('.config', '.claude', '.ssh', 'Library/Keychains')),
                 *(google / name for name in ('Chrome', 'Chrome Beta', 'Chrome Canary', 'Chrome Dev')))
    if inside_bundle(profile, home) or path_key(profile) in map(path_key, protected) or any(
        contains(path, profile) or contains(profile, path) for path in (app, *forbidden)
    ):
        raise SetupError('CHROME_DATA_DIR 必须指向独立的 Chrome 数据目录')
    if inside_bundle(apps, home) or any(contains(path, apps) for path in forbidden):
        raise SetupError('CHROME_APP_DIR 必须指向独立的用户应用目录')
    if profile.is_dir() and next(profile.iterdir(), None) is not None:
        default = home_dir(profile / 'Default', home)
        state = own_path(profile / 'Local State', directory=False)
        preferences = own_path(default / 'Preferences', directory=False)
        if not (state or preferences):
            raise SetupError('现有数据目录缺少独立 Chrome 的标识，请检查 CHROME_DATA_DIR')
    return profile, app


def proxy_settings(port, expected):
    if not re.fullmatch(r'[1-9][0-9]{0,4}', port) or int(port) > 65535:
        raise SetupError('LOCAL_PROXY_PORT 必须在 1–65535 之间')
    try:
        return int(port), ipaddress.IPv4Address(expected)
    except ValueError:
        raise SetupError('请填写有效的 EXPECTED_EXIT_IP（IPv4）') from None


def load_config(path, home):
    # A legacy env file is data. Only known fields and a leading literal $HOME are interpreted.
    own_path(path, directory=False)
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        with os.fdopen(fd, encoding='utf-8') as handle:
            info = os.fstat(handle.fileno())
            if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
                raise SetupError('配置须为当前用户拥有的私有普通文件，请检查权限（0600）')
            content = handle.read(65537)
    except (OSError, UnicodeError):
        raise SetupError(f'无法读取配置文件：{path}') from None
    if len(content) > 65536:
        raise SetupError('配置文件过大')
    values = {}
    for number, line in enumerate(content.split('\n'), 1):
        line = line.strip()
        if not line or line.startswith('#'):
            continue
        match = re.fullmatch(r'([A-Z][A-Z0-9_]*)\s*=\s*(.*)', line)
        if not match or match[1] not in FIELDS | LEGACY_FIELDS:
            raise SetupError(f'配置第 {number} 行格式或字段无效')
        key, value = match.groups()
        if value.startswith(('"', "'")):
            quoted = re.fullmatch(r'''(["'])((?:\\.|(?!\1).)*)\1\s*(?:#.*)?''', value)
            if not quoted:
                raise SetupError(f'配置第 {number} 行引号无效')
            quote, value = quoted.groups()
            value = re.sub(r'''\\([\\"'])''', lambda m: m[1] if m[1] in (quote, '\\') else m[0], value)
        else:
            value = re.split(r'\s+#|^#', value, maxsplit=1)[0].rstrip()
        if re.search(r'[\x00-\x1f\x7f]', value):
            raise SetupError(f'配置第 {number} 行含控制字符')
        if key not in FIELDS:
            continue
        if key.startswith('CHROME_') and (value == '$HOME' or value.startswith('$HOME/')):
            value = str(home) + value[5:]
        values[key] = value
    port, expected = proxy_settings(values.get('LOCAL_PROXY_PORT') or '17898', values.get('EXPECTED_EXIT_IP', ''))
    return chrome_paths(values, home), int(port), expected


def proxy_url(port):
    return f'http://127.0.0.1:{port}'


def check_listener(home, port, ruby):
    path = home_dir(home / CLASH_DIR, home) / 'clash-verge.yaml'
    if own_path(path, directory=False) is None:
        raise ListenerMissing('Clash Verge 尚未生成生效配置，请先导入并启用所用配置')
    result = subprocess.run([ruby, '-ryaml', '-rdate', '-e', r'''
source = File.read(ARGV[0], encoding: 'UTF-8')
begin
  config = YAML.safe_load(source, permitted_classes: [Date, Time, Symbol], aliases: true)
rescue Psych::SyntaxError => error
  # System Psych rejects YAML 1.2 plain URLs in flow sequences.
  raise unless error.problem == "found unexpected ':'"
  lines = source.lines
  line = lines.fetch(error.line - 1)
  start = error.column - 1
  match = line[start..-1].match(/\A[a-z][a-z0-9+.-]*:\/\/[^\s,\[\]{}]+/i)
  raise unless match
  value = match[0]
  line[start, value.length] = "'#{value.gsub("'", "''")}'"
  source = lines.join
  retry
end
port = ARGV[1].to_i
ports = %w[mixed-port port socks-port redir-port tproxy-port]
endpoints = config.values_at('external-controller', 'external-controller-tls')
endpoints << config.dig('dns', 'listen') if config.dig('dns', 'enable')
exit 2 if ports.any? { |key| config[key].to_i == port } ||
  endpoints.compact.any? { |address| address.to_s.end_with?(":#{port}") }
entries = Array(config['listeners']).select do |entry|
  entry['port'].to_s.split(',').any? do |range|
    match = /\A\s*(\d+)\s*(?:-\s*(\d+)\s*)?\z/.match(range)
    raise ArgumentError unless match
    (match[1].to_i..(match[2] || match[1]).to_i).cover?(port)
  end
end
exit 3 if entries.empty?
exit 4 unless entries.size == 1 && entries.first['listen'] == '127.0.0.1' &&
  %w[http mixed].include?(entries.first['type']) && entries.first['port'].to_s == port.to_s
''', str(path), str(port)], capture_output=True, timeout=5)
    if result.returncode == 2:
        raise SetupError('专用端口与 Clash 的通用端口冲突')
    if result.returncode == 3:
        raise ListenerMissing('Clash 生效配置尚未包含所选专用端口')
    if result.returncode != 0:
        raise SetupError('Clash 生效配置中未确认唯一的 127.0.0.1 HTTP/mixed 专用监听')


def check_proxy(port, expected, tools):
    if subprocess.run([tools['nc'], '-z', '-w', '2', '127.0.0.1', str(port)],
                      capture_output=True, timeout=4).returncode:
        raise SetupError('专用代理尚未监听，请先确认 Clash Verge 正在运行')
    result = subprocess.run([tools['curl'], '-q', '--noproxy', '', '--proxy', proxy_url(port),
                             '--fail', '--silent', '--max-time', '10', '--max-filesize', '128',
                             'https://api.ipify.org'], capture_output=True, text=True, timeout=12)
    if result.returncode or result.stdout.strip() != str(expected):
        raise SetupError('专用代理出口未通过校验，请检查网络和 EXPECTED_EXIT_IP')


def process_start(pid):
    libc = ctypes.CDLL(None, use_errno=True)
    mib = (ctypes.c_int * 3)(1, 49, pid)  # macOS KERN_PROCARGS2 preserves argument boundaries.
    buffer = ctypes.create_string_buffer(1024 * 1024)
    size = ctypes.c_size_t(len(buffer))
    if libc.sysctl(mib, 3, buffer, ctypes.byref(size), None, 0):
        if ctypes.get_errno() in (errno.ESRCH, errno.ENOENT):
            return None
        raise SetupError(f'无法读取当前用户的进程 {pid} 启动参数')
    data = buffer.raw[:size.value]
    if len(data) < 4 or b'\0' not in data[4:]:
        raise SetupError(f'进程 {pid} 启动数据不完整')
    count = struct.unpack_from('i', data)[0]
    executable, tail = data[4:].split(b'\0', 1)
    parts = tail.lstrip(b'\0').split(b'\0', max(count, 0))
    if count < 1 or len(parts) != count + 1:
        raise SetupError(f'进程 {pid} 启动参数不完整')
    return Path(os.fsdecode(executable)), [os.fsdecode(arg) for arg in parts[:count]], parts[-1]


def flag_values(args, name):
    values = []
    for index, arg in enumerate(args):
        if arg.startswith(name + '='):
            values.append(arg.split('=', 1)[1])
        elif arg == name:
            values.append(args[index + 1] if index + 1 < len(args) else '')
    return values


def user_processes(ps):
    result = subprocess.run([ps, '-xww', '-o', 'pid=', '-o', 'comm='],
                            check=True, capture_output=True, text=True, timeout=5)
    rows = []
    for line in result.stdout.splitlines():
        entry = line.split(maxsplit=1)
        if len(entry) == 2 and entry[0].isdigit():
            rows.append((int(entry[0]), entry[1]))
    return rows


def chrome_processes(rows, profile):
    for pid, name in rows:
        if name != 'Google Chrome' and not name.endswith('/Contents/MacOS/Google Chrome'):
            continue
        data = process_start(pid)
        if not data or any(arg.startswith('--type=') for arg in data[1]):
            continue
        args = data[1]
        dirs = flag_values(args, '--user-data-dir')
        if any(path_key(Path(directory).resolve()) == path_key(profile) for directory in dirs if directory):
            yield pid, args


def chrome_running(ps, profile, port):
    running = False
    for _, args in chrome_processes(user_processes(ps), profile):
        running = True
        dirs = flag_values(args, '--user-data-dir')
        if len(dirs) != 1 or flag_values(args, '--proxy-server') != [proxy_url(port)] or any(
            arg.split('=', 1)[0] in ('--no-proxy-server', '--proxy-pac-url', '--proxy-auto-detect') for arg in args
        ):
            return 'different'
    return 'matching' if running else 'stopped'


def display(value):
    return '未设置' if value is None else json.dumps(value, ensure_ascii=False)


def report_chrome(rows, profile, home):
    print(f'专用 Chrome 数据目录：{profile}')
    try:
        running = list(chrome_processes(rows, profile))
        if not running:
            print('NOT-RUN 未观察到该目录的 Chrome 主进程')
        for pid, args in running:
            languages = flag_values(args, '-AppleLanguages') or None
            lang = flag_values(args, '--lang') or None
            proxy = '已设置' if any(flag_values(args, '--proxy-server')) else '未观察到'
            print(f'Chrome PID {pid} 启动参数 -AppleLanguages={display(languages)} '
                  f'--lang={display(lang)} --proxy-server={proxy}')
    except SetupError as error:
        print(f'NOT-RUN Chrome 主进程检查：{error}')
    preferences = sorted(profile.glob('*/Preferences'))
    if not preferences:
        print('NOT-RUN 未找到 Chrome 配置文件 Preferences')
    for path in preferences:
        try:
            home_dir(path.parent, home)
            own_path(path, directory=False)
            fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
            with os.fdopen(fd, encoding='utf-8') as handle:
                info = os.fstat(handle.fileno())
                if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_nlink != 1:
                    raise ValueError()
                prefs = json.load(handle)
            fields = ('intl.accept_languages', 'intl.selected_languages', 'webrtc.ip_handling_policy')
            values = {}
            for field in fields:
                group, key = field.split('.')
                value = prefs.get(group, {}).get(key)
                if value is not None and not isinstance(value, str):
                    raise ValueError()
                values[field] = display(value)
            print(display(path.parent.name), *(f'{key}={value}' for key, value in values.items()))
        except (SetupError, OSError, ValueError, AttributeError):
            print(f'NOT-RUN 无法读取 {display(path.parent.name)} 的 Chrome 偏好')
    print('NOT-RUN 实际请求的 Accept-Language 需在专用 Chrome 的 Network 中核对')


def report_claude(rows, config_dir, expected_proxy, executable, home):
    print(f'Claude Code 配置目录：{config_dir}')
    print(f'检查命令自身环境 LANG={display(os.getenv("LANG"))} LC_ALL={display(os.getenv("LC_ALL"))}')
    candidates = (Path(executable), home / '.local/bin/claude', home / 'DevTools/cli/claude-code/bin/claude')
    binaries = {path.resolve() for path in candidates if path.is_file()}
    observed = False
    for pid, name in rows:
        path = Path(name)
        if path.name != 'claude' and path not in binaries and path not in candidates:
            continue
        try:
            data = process_start(pid)
            if not data or data[0].resolve() not in binaries:
                continue
            env = {}
            for item in data[2].split(b'\0'):
                if not item:
                    break
                key, _, value = item.partition(b'=')
                if key in (b'LANG', b'LC_ALL', b'HOME', b'CLAUDE_CONFIG_DIR', b'https_proxy', b'HTTPS_PROXY'):
                    env[key] = os.fsdecode(value)
            directory = Path(env.get(b'CLAUDE_CONFIG_DIR') or Path(env.get(b'HOME') or home) / '.claude')
            proxy = env.get(b'https_proxy') or env.get(b'HTTPS_PROXY')
            if not directory.is_absolute() or directory.resolve() != config_dir:
                continue
            if expected_proxy and proxy != expected_proxy:
                continue
            print(f'Claude Code PID {pid} 启动环境 LANG={display(env.get(b"LANG"))} '
                  f'LC_ALL={display(env.get(b"LC_ALL"))} HTTPS 代理={"已设置" if proxy else "未设置"}')
            observed = True
        except (SetupError, OSError, RuntimeError):
            print(f'NOT-RUN 无法核对候选 Claude Code PID {pid}')
    if not observed:
        print('NOT-RUN 未观察到匹配的 Claude Code 进程，无法确认其启动环境')


def add_environment_dirs(parser):
    parser.add_argument('--chrome-dir', metavar='DIR', type=clean_path, help='专用 Chrome 数据目录的绝对路径')
    parser.add_argument('--claude-dir', metavar='DIR', type=clean_path, help='Claude Code 配置目录的绝对路径')


def report_environment(options, profile, app, port, tools, home):
    if options.chrome_dir is not None:
        profile, _ = chrome_paths({'CHROME_DATA_DIR': str(options.chrome_dir),
                                   'CHROME_APP_DIR': str(app.parent)}, home)
    config_dir = options.claude_dir or clean_path(os.environ.get('CLAUDE_CONFIG_DIR') or str(home / '.claude'))
    settings = json.loads(subprocess.check_output([tools['osascript'], '-l', 'JavaScript', '-e', """
ObjC.import('AppKit')
const prefs = $.NSUserDefaults.standardUserDefaults.persistentDomainForName($.NSGlobalDomain)
const url = $.NSWorkspace.sharedWorkspace.URLForApplicationToOpenURL($.NSURL.URLWithString('claude-cli://open'))
const handler = ObjC.unwrap(url.path)
JSON.stringify({languages: ObjC.deepUnwrap(prefs.objectForKey('AppleLanguages')),
                locale: ObjC.unwrap(prefs.objectForKey('AppleLocale')), handler: handler,
                bundle: handler ? ObjC.unwrap($.NSBundle.bundleWithURL(url).bundleIdentifier) : null})
"""], text=True, stderr=subprocess.PIPE, timeout=8))
    print(f'macOS 首选语言 AppleLanguages={display(settings.get("languages"))} '
          f'地区 AppleLocale={display(settings.get("locale"))}')
    print(f'claude-cli:// 当前默认处理程序：{display(settings.get("handler"))} '
          f'Bundle ID={display(settings.get("bundle"))}')
    rows = user_processes(tools['ps'])
    report_chrome(rows, profile, home)
    expected_proxy = None if options.claude_dir else proxy_url(port)
    report_claude(rows, config_dir.resolve(), expected_proxy, tools['claude'], home)


def browser_url(value):
    try:
        parsed = urlsplit(value)
        if (not re.search(r'[\s\x00-\x1f\x7f\\]', value) and parsed.scheme in ('http', 'https') and
                parsed.hostname and parsed.username is None and (parsed.port is None or parsed.port > 0)):
            return value
    except ValueError:
        pass
    raise SetupError('网址必须是无凭据、空白或控制字符的 HTTP 或 HTTPS URL')


USAGE = '''用法：claude-env chrome open [URL]
      claude-env cc [CLAUDE_ARGS...]
      claude-env cc check | env
      claude-env doctor [--no-network]
      claude-env doctor --environment [--chrome-dir DIR] [--claude-dir DIR]'''


def main(settings_path, args):
    if args in ([], ['--help'], ['-h'], ['help']):
        print(USAGE)
        return
    if args[:2] == ['chrome', 'open'] and len(args) <= 3:
        url = [browser_url(args[2])] if len(args) == 3 else []
    elif (args not in (['doctor'], ['doctor', '--no-network']) and
          args[:2] != ['doctor', '--environment'] and args[0] != 'cc'):
        raise SetupError(USAGE)
    if len(args) > 2 and args[:2] in (['cc', 'check'], ['cc', 'env']):
        raise SetupError(USAGE)

    settings = json.loads(Path(settings_path).read_text())
    home = Path.home().resolve()
    config = clean_path(os.path.abspath(os.environ.get('CLAUDE_ENV_CONFIG') or settings['config']))
    (profile, app), port, expected = load_config(config, home)
    tools = settings['tools']
    if args[:2] == ['doctor', '--environment']:
        parser = argparse.ArgumentParser(prog='claude-env doctor --environment', allow_abbrev=False)
        add_environment_dirs(parser)
        report_environment(parser.parse_args(args[2:]), profile, app, port, tools, home)
        return
    proxy_env = {'HTTP_PROXY': proxy_url(port), 'HTTPS_PROXY': proxy_url(port),
                 'NO_PROXY': 'localhost,127.0.0.1,::1'}
    proxy_env.update({key.lower(): value for key, value in proxy_env.items()})
    if args == ['cc', 'env']:
        print('export ' + ' '.join(f'{key}={value}' for key, value in proxy_env.items()))
        print('unset ALL_PROXY all_proxy')
        return
    check_listener(home, port, tools['ruby'])
    if args != ['doctor', '--no-network']:
        check_proxy(port, expected, tools)

    if args[0] == 'chrome':
        state = chrome_running(tools['ps'], profile, port)
        if state == 'different':
            raise SetupError('专用 Chrome 正在使用其他代理，请关闭该实例后重试')
        launched = subprocess.run([tools['open'], '-n', '-a', tools['chrome'], '--args',
                                   f'--user-data-dir={profile}', f'--proxy-server={proxy_url(port)}',
                                   '--proxy-bypass-list=localhost;127.0.0.1;::1', *url])
        if launched.returncode:
            raise SetupError('未能打开专用 Chrome')
    elif args[0] == 'cc' and args[1:] != ['check']:
        executable = tools['claude']
        environment = {**os.environ, **proxy_env}
        for key in ('ALL_PROXY', 'all_proxy', 'RES_PROXY_USER', 'RES_PROXY_PASS'):
            environment.pop(key, None)
        os.execve(executable, [executable, *args[1:]], environment)
    else:
        print('专用监听配置已确认。')
        if args == ['doctor', '--no-network']:
            print('出口验证未运行。')
        else:
            print('专用代理出口已通过校验。')
        if args[0] == 'doctor':
            if not os.access(tools['claude'], os.X_OK):
                raise SetupError('Claude Code 命令已不可用，请重新运行部署')
            print('Claude Code 命令可执行。账号状态请在使用时确认。')


if __name__ == '__main__':
    try:
        main(sys.argv[1], sys.argv[2:])
    except SetupError as error:
        sys.exit(f'错误：{error}')
    except (OSError, ValueError, subprocess.SubprocessError):
        sys.exit('错误：本机命令或运行环境已不可用，请重新运行部署检查。')
