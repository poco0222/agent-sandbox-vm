#!/usr/bin/env python3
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


def chrome_arguments(pid):
    libc = ctypes.CDLL(None, use_errno=True)
    mib = (ctypes.c_int * 3)(1, 49, pid)  # macOS KERN_PROCARGS2 preserves argument boundaries.
    buffer = ctypes.create_string_buffer(1024 * 1024)
    size = ctypes.c_size_t(len(buffer))
    if libc.sysctl(mib, 3, buffer, ctypes.byref(size), None, 0):
        if ctypes.get_errno() in (errno.ESRCH, errno.ENOENT):
            return []
        raise SetupError('无法读取当前用户的 Chrome 启动参数')
    data = buffer.raw[:size.value]
    if len(data) < 4 or b'\0' not in data[4:]:
        raise SetupError('无法识别当前用户的 Chrome 启动参数')
    count = struct.unpack_from('i', data)[0]
    return [os.fsdecode(arg) for arg in data[4:].split(b'\0', 1)[1].lstrip(b'\0').split(b'\0', count)[:count]]


def flag_values(args, name):
    values = []
    for index, arg in enumerate(args):
        if arg.startswith(name + '='):
            values.append(arg.split('=', 1)[1])
        elif arg == name:
            values.append(args[index + 1] if index + 1 < len(args) else '')
    return values


def chrome_running(ps, profile, port):
    result = subprocess.run([ps, '-xww', '-o', 'pid=', '-o', 'comm='],
                            check=True, capture_output=True, text=True, timeout=5)
    running = False
    for line in result.stdout.splitlines():
        entry = line.split(maxsplit=1)
        if len(entry) != 2 or not entry[0].isdigit() or not (
            entry[1] == 'Google Chrome' or entry[1].endswith('/Contents/MacOS/Google Chrome')
        ):
            continue
        args = chrome_arguments(int(entry[0]))
        if any(arg.startswith('--type=') for arg in args):
            continue
        dirs = flag_values(args, '--user-data-dir')
        if not any(path_key(Path(directory).resolve()) == path_key(profile) for directory in dirs if directory):
            continue
        running = True
        if len(dirs) != 1 or flag_values(args, '--proxy-server') != [proxy_url(port)] or any(
            arg.split('=', 1)[0] in ('--no-proxy-server', '--proxy-pac-url', '--proxy-auto-detect') for arg in args
        ):
            return 'different'
    return 'matching' if running else 'stopped'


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
      claude-env doctor [--no-network]'''


def main(settings_path, args):
    if args in ([], ['--help'], ['-h'], ['help']):
        print(USAGE)
        return
    if args[:2] == ['chrome', 'open'] and len(args) <= 3:
        url = [browser_url(args[2])] if len(args) == 3 else []
    elif args not in (['doctor'], ['doctor', '--no-network']) and args[0] != 'cc':
        raise SetupError(USAGE)
    if len(args) > 2 and args[:2] in (['cc', 'check'], ['cc', 'env']):
        raise SetupError(USAGE)

    settings = json.loads(Path(settings_path).read_text())
    home = Path.home().resolve()
    config = clean_path(os.path.abspath(os.environ.get('CLAUDE_ENV_CONFIG') or settings['config']))
    (profile, _), port, expected = load_config(config, home)
    tools = settings['tools']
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
