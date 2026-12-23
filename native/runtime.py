#!/usr/bin/env python3
import ctypes
import errno
from hashlib import sha256
import http.client
import ipaddress
import json
import os
from pathlib import Path
import re
import shlex
import tempfile
import threading
import socket
import stat
import struct
import subprocess
import sys
import unicodedata
from typing import NamedTuple
from urllib.parse import urlsplit


class SetupError(Exception):
    pass


class ListenerMissing(SetupError):
    pass


FIELDS = {'LOCAL_PROXY_PORT', 'EXPECTED_EXIT_IP', 'CHROME_DATA_DIR', 'CHROME_APP_DIR'}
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


ISOLATED_FIELDS = FIELDS | {'EXPECTED_PROXY_GROUP', 'CLAUDE_CONFIG_DIR'}


def config_values(path, home, *, ignored=()):
    # Only conflict checks may ignore historical fields. Launchers require all six.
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
        if not match or match[1] not in (FIELDS | ignored if ignored else ISOLATED_FIELDS):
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
        if key in values:
            raise SetupError('配置字段重复')
        if key in ignored:
            continue
        if key.endswith('_DIR') and (value == '$HOME' or value.startswith('$HOME/')):
            value = str(home) + value[5:]
        values[key] = value
    if not ignored and (values.keys() != ISOLATED_FIELDS or not all(v.strip() for v in values.values())):
        raise SetupError('独立环境的六项配置不完整')
    return values


def proxy_url(port):
    return f'http://127.0.0.1:{port}'


def node_digest(node):
    data = {k: v for k, v in node.items() if k != 'name'}
    return sha256(json.dumps(data, ensure_ascii=False, sort_keys=True).encode()).hexdigest()


def route_digest(first_digest, landing):
    exit_node = {k: v for k, v in landing.items() if k not in ('name', 'dialer-proxy')}
    exit_node['ip-version'] = 'ipv4'
    return sha256((first_digest + node_digest(exit_node)).encode()).hexdigest()[:20]


DEFAULT_CONTROLLER = f'/var/run/clash-verge-service/users/{os.getuid()}/verge-mihomo.sock'
GETCONF = '/usr/bin/getconf'
API_LIMIT = 8 * 1024 * 1024
PROXY_TYPES = {'ss': 'shadowsocks', 'ssr': 'shadowsocksr'}


class ListenerConflict(ValueError):
    pass


class ListenerUnknown(ValueError):
    pass


def service_placeholder(path, getconf):
    # Verge service mode leaves only this exact macOS per-user placeholder absent. Ignore TMPDIR.
    if path.name != 'verge-mihomo.sock':
        return False
    temp = Path(subprocess.check_output([getconf, 'DARWIN_USER_TEMP_DIR'], text=True, timeout=2,
                                       stderr=subprocess.DEVNULL, env={'PATH': '/usr/bin:/bin'}).strip())
    if not temp.is_absolute() or path.parent not in (temp, temp.resolve()):
        return False
    info = temp.lstat()
    return stat.S_ISDIR(info.st_mode) and info.st_uid == os.getuid() and not info.st_mode & 0o077


def controller_socket(path):
    info = path.lstat()
    if not stat.S_ISSOCK(info.st_mode) or info.st_uid not in (0, os.getuid()) or info.st_nlink != 1:
        raise OSError
    for parent in path.parents:
        entry = parent.lstat()
        # macOS has root-owned aliases such as /var and /tmp.
        if entry.st_uid not in (0, os.getuid()) or (stat.S_ISLNK(entry.st_mode) and entry.st_uid != 0):
            raise OSError
    return info


class UnixHTTP(http.client.HTTPConnection):
    def __init__(self, path, timeout, pid):
        super().__init__('localhost', timeout=timeout)
        self.path = path
        self.pid = pid

    def connect(self):
        connection = socket.socket(socket.AF_UNIX)
        try:
            connection.settimeout(self.timeout)
            before = controller_socket(self.path)
            connection.connect(os.fspath(self.path))
            # Darwin SOL_LOCAL / LOCAL_PEERPID. Authenticate only after binding to the listener.
            if self.pid is not None and connection.getsockopt(0, 2) != self.pid:
                raise ListenerConflict
            if not os.path.samestat(before, self.path.lstat()):
                raise OSError
        except (OSError, ListenerConflict):
            connection.close()
            raise
        self.sock = connection


def controller_path(configured, default=DEFAULT_CONTROLLER, getconf=GETCONF):
    if not isinstance(configured, str) or re.search(r'[\x00-\x1f\x7f]', configured):
        raise ValueError
    path = Path(configured)
    if not path.is_absolute() or '..' in path.parts:
        raise ValueError
    try:
        controller_socket(path)
    except FileNotFoundError:
        if configured == default or not service_placeholder(path, getconf):
            raise
        path = Path(default)
        controller_socket(path)
    return path


def unique_object(items):
    result = dict(items)
    if len(result) != len(items):
        raise ValueError
    return result


def api_get(path, headers, endpoint, timeout=2, *, pid=None):
    connection = UnixHTTP(path, timeout, pid)
    connection.connect()
    peer = connection.sock
    def expire():
        try:
            peer.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass
    timer = threading.Timer(timeout, expire)
    timer.start()
    try:
        connection.request('GET', endpoint, headers=headers)
        response = connection.getresponse()
        data = response.read(API_LIMIT + 1)
        if response.status != 200 or len(data) > API_LIMIT:
            raise ValueError
        result = json.loads(data, object_pairs_hook=unique_object)
        if not isinstance(result, dict):
            raise ValueError
        return result
    finally:
        timer.cancel()
        connection.close()


def external_identity(listener, group, node):
    # The exit is fixed. Its upstream dialer can still select another transit node.
    if (not isinstance(listener.get('name'), str) or not listener['name'].strip()
            or listener.get('listen') != '127.0.0.1' or listener.get('type') not in ('http', 'mixed')
            or 'rule' in listener or 'rule-set' in listener
            or group.get('name') != listener.get('proxy') or group.get('type') != 'select'
            or group.keys() - {'name', 'type', 'proxies', 'icon', 'hidden'}
            or group.get('proxies') != [node.get('name')] or not node.get('name')
            or not node.get('server') or not node.get('port') or not node.get('type')):
        raise SetupError('已有专用监听或落地节点已变化，请恢复接入时的配置。')
    fixed = {k: v for k, v in node.items() if k != 'dialer-proxy'}
    return sha256(json.dumps([listener, fixed], sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def read_listener(home, port, ruby, group, fingerprints=None, *, external=None):
    try:
        path = home_dir(home / CLASH_DIR, home) / 'clash-verge.yaml'
        info = own_path(path, directory=False)
    except SetupError:
        if external is None:
            raise
        raise ValueError from None  # Untrusted file, no evidence of a changed binding.
    if info is None:
        raise ListenerMissing('Clash Verge 尚未生成生效配置，请先导入并启用所用配置')
    if info.st_size > API_LIMIT or info.st_mode & 0o022:
        raise ValueError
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
require 'json'
groups = Array(config['proxy-groups']).count { |g| g['name'] == ARGV[2] }
exit 5 unless groups == 1 && entries.first['proxy'] == ARGV[2] &&
  Array(config['proxies']).none? { |p| p['name'] == ARGV[2] } &&
  !entries.first.key?('rule') && !entries.first.key?('rule-set')
route = binding = nil
if ARGV[5] == 'external'
  inbound = entries.first['name']
  exit 5 unless config['listeners'].count { |entry| entry['name'] == inbound } == 1
  selector = config['proxy-groups'].find { |g| g['name'] == ARGV[2] }
  target = Array(selector['proxies']).first
  nodes = Array(config['proxies']).select { |p| p['name'] == target }
  exit 5 unless nodes.size == 1 && config['proxy-groups'].none? { |g| g['name'] == target }
  binding = [selector, nodes.first]
end
if ARGV[2].match?(/\Aasvm-host-[a-z0-9-]+-[a-f0-9]{20}\z/)
  name = ARGV[2]
  inbound = entries.first['name']
  exit 5 unless inbound.is_a?(String) && !inbound.strip.empty? &&
    config['listeners'].count { |entry| entry['name'] == inbound } == 1
  selector = config['proxy-groups'].find { |g| g['name'] == name }
  exit 5 unless selector == {'name'=>name, 'type'=>'select', 'proxies'=>[name+'-exit']}
  unique = lambda do |key|
    rows = config['proxies'].select { |row| row['name'] == key }
    exit 5 unless rows.size == 1 && config['proxy-groups'].none? { |g| g['name'] == key }
    rows.first
  end
  outbound = unique.call(name+'-exit')
  exit 5 unless outbound['dialer-proxy'].to_s.start_with?('asvm-host-') && outbound['ip-version'] == 'ipv4'
  route = [unique.call(outbound['dialer-proxy']), outbound]
end
dialers = Array(config['proxies']).group_by { |p| p['name'] }.transform_values do |rows|
  rows.size == 1 ? rows.first.fetch('dialer-proxy', '') : nil
end
keys = {}
if ARGV[4] == 'observe'
  require 'digest'
  Array(config['proxies']).each do |node|
    data = node.reject { |k,_| k == 'dialer-proxy' }
    keys[node['name']] = Digest::SHA256.hexdigest(JSON.generate(data.sort))
  end
end
puts JSON.generate([config.fetch('mode','rule'), config['rules'], config.dig('tun','enable'), config['ipv6'],
                    config['dns'].is_a?(Hash) ? config['dns']['ipv6'] : nil, route,
                    config.fetch('external-controller-unix', ARGV[3]), config['secret'], dialers, entries.first, keys, binding])
''', str(path), str(port), group, DEFAULT_CONTROLLER, 'observe' if fingerprints is not None else '',
        'external' if external is not None else ''],
                            capture_output=True, timeout=5,
                            env={'PATH': '/usr/bin:/bin', 'LANG': 'en_US.UTF-8'})
    if result.returncode == 2:
        raise SetupError('专用端口与 Clash 的通用端口冲突')
    if result.returncode == 3:
        raise ListenerMissing('Clash 生效配置尚未包含所选专用端口')
    if result.returncode == 5:
        raise SetupError('专用监听没有绑定所选代理组，请重新加载正确的订阅')
    if result.returncode == 4:
        raise SetupError('Clash 生效配置中未确认唯一的 127.0.0.1 HTTP/mixed 专用监听')
    if result.returncode:
        raise ValueError
    mode, rules, tun, ipv6, dns_ipv6, route, controller, secret, dialers, listener, keys, binding = json.loads(result.stdout)
    if external is not None:
        if external_identity(listener, *binding) != external:
            raise SetupError('已有专用监听或落地节点已变化，请恢复接入时的配置。')
        fingerprints[None] = (binding[1]['name'], binding[1]['type'])
    if fingerprints is not None:
        fingerprints.update(keys)
    if route and route_digest(node_digest(route[0]), route[1]) != group[-20:]:
        raise SetupError('专用入口的首跳或落地配置发生变化，请恢复原订阅扩展')
    return mode, rules, tun, ipv6, dns_ipv6, route, controller, secret, dialers, listener


# The same policy is used for the local overlay and runtime checks.
SUFFIXES = ('anthropic.com', 'claude.ai', 'claude.com', 'clau.de', 'claudemcpclient.com',
            'claudemcpcontent.com', 'claudeusercontent.com')
EXACT = ('anthropic.auth0.com', 'anthropic.com.cdn.cloudflare.net', 'servd-anthropic-website.b-cdn.net',
         'anthropic-com.ghost.io', 'browser-intake-us5-datadoghq.com', 'cdn.usefathom.com')


TARGETS = (tuple(('DOMAIN-SUFFIX', name) for name in SUFFIXES) +
           tuple(('DOMAIN', name) for name in EXACT) +
           (('IP-CIDR', ipaddress.ip_network('160.79.104.0/21')),
            ('IP-CIDR', ipaddress.ip_network('153.61.224.0/22')),
            ('IP-CIDR6', ipaddress.ip_network('2607:6bc0::/32'))))


def required_rules():
    return [f'{kind},{target},REJECT' + (',no-resolve' if kind.startswith('IP-') else '')
            for kind, target in TARGETS]


def protected_rules(rules, live=None, prefix=None):
    if not isinstance(rules, list):
        return False
    remaining = set(TARGETS)
    for index, rule in enumerate(rules):
        if not isinstance(rule, str) or (live is not None and index >= len(live)):
            return False
        parts = [part.strip() for part in rule.split(',')]
        kind = parts[0].upper()
        if kind == 'MATCH' and len(parts) == 2 and parts[1] in ('REJECT', 'REJECT-DROP'):
            if live is not None and not same_rule(live[index], kind, '', parts[1]):
                return False
            if prefix is not None:
                prefix.append(parts)
            continue
        if len(parts) < 3 or not parts[1] or not parts[2]:
            return False
        reject = parts[2] in ('REJECT', 'REJECT-DROP')
        name = parts[1].lower()
        if kind in ('IP-CIDR', 'IP-CIDR6'):
            if parts[3:] not in ([], ['no-resolve']) or not re.fullmatch(r'[a-f0-9:.]+/[0-9]+', name):
                return False
            try:
                name = ipaddress.ip_network(name)
            except ValueError:
                return False
            if name.version != (4 if kind == 'IP-CIDR' else 6):
                return False
            # A resolving rule can intercept even a pending domain before its denial.
            if not reject and any((len(parts) == 3 if isinstance(target, str) else
                                   name.version == target.version and name.overlaps(target))
                                  for _, target in remaining):
                return False
        elif len(parts) != 3:
            return False
        elif kind in ('DOMAIN', 'DOMAIN-SUFFIX'):
            name = name.rstrip('.')
            if not name or name.startswith('.') or '..' in name or re.search(r'[\s*?]', name):
                return False
            if not reject and any(name == target or (kind == 'DOMAIN-SUFFIX' and target.endswith('.' + name))
                                  or (typ == 'DOMAIN-SUFFIX' and name.endswith('.' + target))
                                  for typ, target in remaining if isinstance(target, str)):
                return False
        elif not reject and not (kind == 'GEOSITE' and name in ('google', 'google-gemini', 'youtube')):
            return False
        if live is not None and not same_rule(live[index], kind, name, parts[2]):
            return False
        if prefix is not None:
            prefix.append(parts)
        if reject:
            remaining.discard((kind, name))
            if not remaining:
                return True
    return False


SERVICE_CORE = Path('/Library/Application Support/clash-verge-service/cores/verge-mihomo')
CORE_NOTICE = '系统服务的内核文件因权限限制未核实。已核对监听、控制器和运行进程。'
NETWORK_DRIFT = 'Clash 网络状态发生变化，请重新检查后重试。'
NETWORK_ERRORS = (OSError, ValueError, AttributeError, TypeError, KeyError, IndexError, OverflowError,
                  RecursionError, subprocess.SubprocessError, http.client.HTTPException)


def listener_pid(lines, port):
    columns = None
    owners = []
    for line in lines:
        if line.startswith('Proto'):
            columns = line.replace('Local Address', 'Local').replace('Foreign Address', 'Foreign').split()
            if columns[:6] != ['Proto', 'Recv-Q', 'Send-Q', 'Local', 'Foreign', '(state)']:
                raise ValueError
            index = columns.index('process:pid' if 'process:pid' in columns else 'pid')
            continue
        row = line.split()
        if len(row) < 6 or row[5] != 'LISTEN' or not row[3].endswith(f'.{port}'):
            continue
        # Reject wildcard/parallel listeners and shifted columns, including names containing spaces.
        if row[0] != 'tcp4' or row[3] != f'127.0.0.1.{port}' or row[4] != '*.*' or owners:
            raise ListenerConflict
        if not columns or len(row) != len(columns) or not all(x.isdecimal() for x in row[6:index]):
            raise ValueError
        pid = row[index].partition(':')[2] if columns[index] == 'process:pid' else row[index]
        if not pid.isdecimal() or not int(pid):
            raise ValueError
        owners.append(int(pid))
    if not owners:
        raise ListenerUnknown
    return owners[0]


def nettop_pid(table, port):
    # One numeric TCP sample. A socket belongs only to its current process block.
    def endpoint(value, family):
        address, _, number = value.rpartition(':' if family == 'tcp4' else '.')
        if not re.fullmatch('[1-9][0-9]{0,4}', number) or int(number) > 65535:
            raise ListenerUnknown
        if address != '*':
            host, zone, scope = address.partition('%')
            if zone and not re.fullmatch('[a-zA-Z0-9_.-]+', scope):
                raise ListenerUnknown
            try:
                (ipaddress.IPv4Address if family == 'tcp4' else ipaddress.IPv6Address)(host)
            except ValueError:
                raise ListenerUnknown from None
        return address, int(number)

    lines = table.split('\n')
    if lines[0] != ',state,' or lines[-1] != '':
        raise ListenerUnknown
    pid = owner = None
    for line in lines[1:-1]:
        fields = line.split(',')
        if len(fields) != 3 or fields[2] or not line.isprintable():
            raise ListenerUnknown
        label, state, _ = fields
        if not state:
            name, _, number = label.rpartition('.')
            if (not name.strip() or '<->' in name or name.startswith(('tcp4 ', 'tcp6 ')) or
                    not re.fullmatch('[1-9][0-9]{0,9}', number) or int(number) > 2147483647):
                raise ListenerUnknown
            pid = int(number)
            continue
        family, _, pair = label.partition(' ')
        if not pid or family not in ('tcp4', 'tcp6') or pair.count('<->') != 1:
            raise ListenerUnknown
        local, remote = pair.split('<->')
        address, number = endpoint(local, family)
        if state != 'Listen':
            if state not in ('Established', 'CloseWait', 'FinWait1', 'FinWait2', 'SynSent', 'SynReceived',
                             'Closing', 'LastAck', 'TimeWait', 'Closed') or endpoint(remote, family)[0] == '*':
                raise ListenerUnknown
            continue
        if remote != ('*:*' if family == 'tcp4' else '*.*'):
            raise ListenerUnknown
        if number == port:
            if owner or family != 'tcp4' or address != '127.0.0.1':
                raise ListenerConflict
            owner = pid
    if not owner:
        raise ListenerUnknown
    return owner


def core_file(home, path, uid):
    service = path == SERVICE_CORE
    app = Path('Clash Verge.app/Contents/MacOS/verge-mihomo')
    if service:
        if uid != 0:
            raise ListenerConflict
        base = SERVICE_CORE.parents[1]
    else:
        if uid not in (0, os.getuid()) or path not in (Path('/Applications') / app, home / 'Applications' / app):
            raise ListenerConflict
        base = path.parents[2]
        if path.resolve(strict=True) != path:
            raise ListenerConflict
    entry = base
    for part in ('', *path.relative_to(base).parts):
        entry /= part
        try:
            info = entry.lstat()
        except PermissionError as error:
            if service and entry != base and error.errno in (errno.EACCES, errno.EPERM):
                return None
            raise
        kind = stat.S_ISREG if entry == path else stat.S_ISDIR
        # A user-owned app bundle can contain a root-owned privileged core.
        owners = (0, uid) if service or entry == path else (0, os.getuid())
        if (not kind(info.st_mode) or info.st_uid not in owners or info.st_mode & 0o022
                or (entry == path and (info.st_nlink != 1 or not info.st_mode & 0o111))):
            raise ListenerConflict
    return info.st_dev, info.st_ino, info.st_ctime_ns


def listener_owner(home, port):
    def command(*args):
        return subprocess.check_output(args, timeout=3, stderr=subprocess.DEVNULL,
                                       env={'LC_ALL':'C', 'PATH':'/usr/bin:/bin'}).decode('ascii', 'replace')
    table = command('/usr/sbin/netstat', '-anv', '-p', 'tcp')
    if table == '':
        pid = nettop_pid(command('/usr/bin/nettop', '-L', '1', '-m', 'tcp', '-n', '-J', 'state'), port)
    else:
        pid = listener_pid(table.splitlines(), port)
    uid = int(command('/bin/ps', '-p', str(pid), '-o', 'uid=').strip())
    buffer = ctypes.create_string_buffer(4096)
    if ctypes.CDLL('/usr/lib/libproc.dylib').proc_pidpath(pid, buffer, len(buffer)) <= 0:
        raise OSError
    path = Path(os.fsdecode(buffer.value))
    return pid, uid, path, core_file(home, path, uid)


def controller_headers(secret):
    if not isinstance(secret, str) or len(secret) > 4096 or not secret.isascii() or not secret.isprintable():
        raise ValueError
    return {'Authorization': f'Bearer {secret}'} if secret else {}


def live_network(home, port, configured, secret):
    owner = listener_owner(home, port)
    path = controller_path(configured)
    info = controller_socket(path)
    if secret is None:
        secret = ''
    headers = controller_headers(secret)
    def get(endpoint):
        return api_get(path, headers, endpoint, pid=owner[0])
    config = get('/configs')
    rules = get('/rules')['rules']
    proxies = get('/proxies')['proxies']
    if not os.path.samestat(info, controller_socket(path)) or listener_owner(home, port) != owner:
        raise ValueError
    return (*owner, info.st_dev, info.st_ino), config, rules, proxies


def selected_chain(proxies, group, route, dialers=None, external_node=None):
    chain = {}
    name = group
    while isinstance(name, str) and name.strip() and name not in chain and len(chain) < 64:
        if name.upper() in ('DIRECT', 'REJECT', 'REJECT-DROP', 'PASS', 'GLOBAL', 'COMPATIBLE'):
            return None
        node = proxies.get(name)
        if not isinstance(node, dict) or node.get('name', name) != name or not isinstance(node.get('type'), str):
            return None
        kind = node['type'].lower().replace('-', '')
        chain[name] = (kind, node.get('id'))
        dialer = node.get('dialer-proxy', '')
        if kind in ('selector', 'urltest', 'fallback', 'loadbalance'):
            if dialer != '' or (dialers is not None and name in dialers):
                return None
            name = node.get('now')
            if not isinstance(node.get('all'), list) or name not in node['all']:
                return None
            continue
        if len(chain) < 2 or kind not in (
                'shadowsocks', 'shadowsocksr', 'http', 'socks5', 'vmess', 'vless', 'trojan', 'wireguard',
                'hysteria', 'hysteria2', 'snell', 'ssh', 'tuic', 'mieru', 'anytls'):
            return None
        if not isinstance(dialer, str) or (dialers is not None and dialers.get(name, dialer) != dialer):
            return None
        if dialer:
            name = dialer
            continue
        if route:
            first, outbound = route
            if (list(chain) != [group, outbound['name'], first['name']] or chain[group][0] != 'selector'
                    or proxies[group]['all'] != [outbound['name']]
                    or any(chain[p['name']][0] != PROXY_TYPES.get(p['type'], p['type']) for p in route)):
                return None
        if external_node:
            exit_name, kind = external_node
            if (chain[group][0] != 'selector' or proxies[group]['all'] != [exit_name]
                    or list(chain)[1] != exit_name or chain[exit_name][0] != PROXY_TYPES.get(kind, kind)):
                return None
        return list(chain.items())
    return None


def same_rule(rule, kind, name, action):
    extra = rule.get('extra')
    if rule.get('disabled', False) is not False or (extra is not None and extra.get('disabled', False) is not False):
        return False
    actual = rule['type'].upper().replace('-', '')
    payload = rule['payload']
    if kind in ('IP-CIDR', 'IP-CIDR6'):
        # Mihomo reports both address families as IPCIDR and omits no-resolve.
        return (actual in ('IPCIDR', kind.replace('-', '')) and isinstance(payload, str)
                and ipaddress.ip_network(payload) == name and rule['proxy'] == action)
    if kind in ('DOMAIN', 'DOMAIN-SUFFIX'):
        payload = payload.rstrip('.')
    return actual == kind.replace('-', '') and payload.lower() == name and rule['proxy'] == action


class Network(NamedTuple):
    checks: dict
    identity: tuple
    problem: str

    def require(self):
        if self.problem:
            raise SetupError(self.problem)
        return self.identity


def runtime_checks(config, port, mode='rule', tun=None, ipv6=None):
    checks = dict(listener=True, mode=None, tun=None, ipv6=None)
    for key in ('mixed-port', 'port', 'socks-port', 'redir-port', 'tproxy-port'):
        common = config.get(key, 0)
        if isinstance(common, str) and re.fullmatch('[0-9]{1,5}', common):
            common = int(common)
        if type(common) is not int or not 0 <= common <= 65535:
            checks['listener'] = None
        elif common == port:
            checks['listener'] = False
            break
    modes = [value.lower() if isinstance(value, str) else None for value in (mode, config.get('mode'))]
    if all(value in ('rule', 'direct', 'global') for value in modes):
        checks['mode'] = modes == ['rule', 'rule']
    live_tun = config.get('tun')
    for key, saved, current, expected in (
            ('tun', tun, live_tun.get('enable') if isinstance(live_tun, dict) else None, True),
            ('ipv6', ipv6, config.get('ipv6'), False)):
        if any(type(value) is bool and value != expected for value in (saved, current)):
            checks[key] = False
        elif current is expected and (saved is None or saved is expected):
            checks[key] = True
    return checks


def check_listener(home, port, ruby, group, nc='/usr/bin/nc', *, observation=None, external=None):
    checks = dict(listener=None, reject=None, mode=None, tun=None, ipv6=None, dns_ipv6=None, group=None,
                  core_file=None, network=None)
    def blocked(message, key=None):
        if key:
            checks[key] = checks['network'] = False
        return Network(checks, (), message)

    try:
        keys = {} if observation is not None or external is not None else None
        mode, rules, tun, ipv6, dns, route, configured, secret, dialers, listener = read_listener(
            home, port, ruby, group, keys, external=external)
    except ListenerMissing:
        raise
    except SetupError:
        if external is not None:
            return blocked('已有专用监听或落地节点已变化，请恢复接入时的配置并重载。', 'listener')
        if group.startswith('asvm-host-'):
            return blocked('固定双跳的监听、首跳或落地与部署不符，请恢复原订阅扩展并重载。', 'listener')
        return blocked('专用监听、组绑定或双跳配置异常，请核对当前订阅和端口并重新加载。', 'listener')
    except NETWORK_ERRORS:
        return blocked('无法核实 Clash 生效配置，请检查文件及权限后重载。')
    checks['dns_ipv6'] = not dns if type(dns) is bool else None
    try:
        owner, config, live, proxies = live_network(home, port, configured, secret)
        check_socket(port, {'nc': nc})
        checks['core_file'] = True if owner[3] is not None else None
        checks.update(runtime_checks(config, port, mode, tun, ipv6))
        checks['ipv6_config'] = ipv6 is False if type(ipv6) is bool else None
        if not isinstance(live, list) or not isinstance(proxies, dict) or (dns is not None and type(dns) is not bool):
            raise ValueError
        prefix = []
        checks['reject'] = protected_rules(rules, live, prefix)
        chain = selected_chain(proxies, group, route, dialers, keys[None] if external is not None else None)
        checks['group'] = bool(chain)
    except ListenerUnknown:
        return blocked('无法确认专用监听归属，系统未返回对应进程。请核对进程查看权限及 Clash 运行状态后重试。')
    except (ListenerConflict, SetupError):
        return blocked('专用监听或控制器归属异常，请检查端口占用和 Clash 安装位置后重试。', 'listener')
    except NETWORK_ERRORS:
        return blocked('无法核实 Clash 运行状态，请检查本机进程查看权限、控制器和专用监听归属后重试。')
    for key, message in (
            ('listener', '运行中的 Clash 通用端口与专用监听冲突，请核对端口并重载。'),
            ('mode', '请将 Clash 切换为规则模式并重新加载。'),
            ('tun', '请开启 Clash 的 TUN 并重新加载，核对配置和运行状态。'),
            ('ipv6', '请在 Clash 中关闭 IPv6 并重新加载。'),
            ('dns_ipv6', '代理 DNS 已开启 IPv6，请关闭后重新加载。'),
            ('reject', '请核对完整的 Anthropic 拒绝规则、顺序和启用状态并重新加载。'),
            ('group', '固定双跳与当前选择不符，请恢复部署时的首跳和落地并重载。' if route else
                      '专用代理组未选中有效代理，请核对分组和当前节点后重载。')):
        if checks[key] is False:
            return blocked(message, key)
    for key, label in (('listener', '通用端口'), ('mode', '规则模式'), ('tun', 'TUN'), ('ipv6', 'IPv6')):
        if checks[key] is None:
            return blocked(f'无法核实 Clash 的{label}，请核对生效配置和控制器状态后重载。')
    checks['network'] = True
    if observation is not None:
        # A dialer is an upstream hop, not the selected exit.
        nodes = [(name, kind, keys.get(name, uid)) for name, (kind, uid) in chain
                 if kind not in ('selector', 'urltest', 'fallback', 'loadbalance')]
        observation['selection'] = tuple(sha256(json.dumps(node).encode()).digest() for node in nodes)
    digest = sha256(json.dumps((owner, prefix, chain, tun, ipv6, dns, port, group, listener), default=str).encode()).digest()
    return Network(checks, (owner[0], digest), '')


def network_notice(checks):
    return ' '.join(message for key, message in (
        ('core_file', CORE_NOTICE), ('dns_ipv6', '配置未明确 DNS 的 IPv6 开关，无法确认。')
    ) if checks.get(key) is None)


def check_socket(port, tools):
    if subprocess.run([tools['nc'], '-z', '-w', '2', '127.0.0.1', str(port)],
                      capture_output=True, timeout=4).returncode:
        raise SetupError('专用代理尚未监听，请先确认 Clash Verge 正在运行')


def check_proxy(port, expected, tools):
    check_socket(port, tools)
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
    _, tail = data[4:].split(b'\0', 1)
    parts = tail.lstrip(b'\0').split(b'\0', max(count, 0))
    if count < 1 or len(parts) != count + 1:
        raise SetupError(f'进程 {pid} 启动参数不完整')
    return [os.fsdecode(arg) for arg in parts[:count]]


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
        args = process_start(pid)
        if not args or any(arg.startswith('--type=') for arg in args):
            continue
        dirs = flag_values(args, '--user-data-dir')
        if any(path_key(Path(directory).resolve()) == path_key(profile) for directory in dirs if directory):
            yield pid, args


def chrome_running(ps, profile, port):
    running = False
    for _, args in chrome_processes(user_processes(ps), profile):
        running = True
        if (flag_values(args, '--force-webrtc-ip-handling-policy') != [WEBRTC] or
                flag_values(args, '-AppleLanguages') != [LANGUAGES] or
                flag_values(args, '--proxy-bypass-list') != [BYPASS]):
            return 'different'
        dirs = flag_values(args, '--user-data-dir')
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


WEBRTC = 'disable_non_proxied_udp'
LANGUAGES = '<array><string>en-US</string></array>'
BYPASS = 'localhost;127.0.0.1;::1'


ACCOUNT_PREFIX = '.claude-asvm-'


def isolated_paths(home, name):
    if not re.fullmatch('[a-z][a-z0-9]*(?:-[a-z0-9]+)*', name) or len(name) > 32:
        raise SetupError('环境名称无效')
    return (home / 'Library/Application Support/Google' / ('Chrome-ASVM-' + name),
            home / (ACCOUNT_PREFIX + name), home / 'Applications' / ('Claude Chrome - ' + name + '.app'))


def isolated_config(path, home, name=None):
    home_dir(path.parent, home)
    values = config_values(path, home)
    profile, app = chrome_paths(values, home)
    account = home_dir(clean_path(values['CLAUDE_CONFIG_DIR']), home)
    if name is not None:
        paths = isolated_paths(home, name)
        if (profile, account, app.parent) != (paths[0], paths[1], paths[2].parent):
            raise SetupError('专用目录已改变，请检查该环境的私有配置')
        app = paths[2]
    if any(contains(root, account) or contains(account, root) for root in
           (profile, home / '.claude', home / 'Library', home / 'DevTools', home / '.ssh', home / '.config')):
        raise SetupError('账号目录与受保护目录重叠')
    port, expected = proxy_settings(values['LOCAL_PROXY_PORT'], values['EXPECTED_EXIT_IP'])
    return profile, account, app, port, expected, values['EXPECTED_PROXY_GROUP']


def webrtc(profile, *, seed=False):
    directory = profile / 'Default'
    own_path(directory, directory=True)
    pref = directory / 'Preferences'
    info = own_path(pref, directory=False)
    data = json.loads(pref.read_bytes()) if info else {}
    if not isinstance(data, dict) or not isinstance(data.get('webrtc', {}), dict):
        raise SetupError('专用 Chrome 偏好格式异常，请先检查数据目录')
    if data.get('webrtc', {}).get('ip_handling_policy') == WEBRTC:
        return True
    if not seed:
        return False
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    data.setdefault('webrtc', {})['ip_handling_policy'] = WEBRTC
    fd, temporary = tempfile.mkstemp(dir=directory)
    try:
        with os.fdopen(fd, 'w') as handle:
            json.dump(data, handle)
        if file_stat(pref) != info:
            raise SetupError('Chrome 偏好文件已变化，请关闭专用浏览器后重试')
        os.replace(temporary, pref)
    finally:
        Path(temporary).unlink(missing_ok=True)
    return True


def isolated_env(port, source=None):
    source = os.environ if source is None else source
    keep = {'CLAUDE_CODE_ENTRYPOINT', 'CLAUDE_CODE_EMIT_SESSION_STATE_EVENTS'}
    env = {key: value for key, value in source.items() if key in keep or not (
        key.upper().startswith(('ANTHROPIC_', 'CLAUDE_', 'OPENAI_', 'RES_PROXY_', 'AWS_', 'GOOGLE_APPLICATION_',
                                'AZURE_', 'CLOUD_ML_', 'DYLD_')) or
        key.upper().endswith('_PROXY') or key.upper() in ('NODE_OPTIONS', 'NODE_EXTRA_CA_CERTS', 'SSL_CERT_FILE',
                                                         'SSL_CERT_DIR', 'CURL_CA_BUNDLE', 'BASH_ENV', 'ENV'))}
    for key, value in [('http_proxy', proxy_url(port)), ('https_proxy', proxy_url(port)),
                       ('no_proxy', 'localhost,127.0.0.1,::1')]:
        env[key] = env[key.upper()] = value
    env.update(DISABLE_UPDATES='1', DISABLE_AUTOUPDATER='1')
    return env


def check_cli(tools):
    path = Path(tools['claude'])
    if path.is_absolute() and path.is_file() and os.access(path, os.X_OK):
        digest = sha256()
        with path.open('rb') as binary:
            for block in iter(lambda: binary.read(1024 * 1024), b''):
                digest.update(block)
        if digest.hexdigest() == tools.get('claude_sha256'):
            return
    raise SetupError('需要官方 Claude Code 2.1.332，请继续部署或更新主机入口')


def isolated_main(settings, args):
    home = Path.home().resolve()
    profile, account, _, port, expected, group = isolated_config(Path(settings['config']), home, settings['name'])
    tools = settings['tools']
    chrome = args[:2] == ['chrome', 'open'] and len(args) <= 3
    status = args in (['status'], ['status', '--no-network'], ['cc', 'check'])
    usage = args == ['usage-proxy']
    if not usage and not chrome and not status and args[:1] != ['cc']:
        raise SetupError('使用 chrome open [URL]、cc 或 status [--no-network]')
    offline = args == ['status', '--no-network'] or args[1:] in (['--help'], ['-h'], ['--version'], ['-v'])
    env = isolated_env(port)
    env['CLAUDE_CONFIG_DIR'] = str(account)
    if '--handle-uri' in args or any(arg.startswith('--handle-uri=') for arg in args):
        from links import validate_uri
        if len(args) != 3 or args[:2] != ['cc', '--handle-uri']:
            raise SetupError('无效的专用链接')
        try:
            validate_uri(args[2])
        except ValueError:
            raise SetupError('专用链接格式无效，请从环境入口打开') from None
        helpers = home_dir(Path(__file__).parent / 'terminal-tools', home)
        for name in ('open', 'osascript'):
            helper = helpers / name
            if not own_path(helper, False) or not os.access(helper, os.X_OK) or helper.stat().st_mode & 0o077:
                raise SetupError('终端入口不完整，已拒绝打开专用链接')
        env['PATH'] = str(helpers) + ':/usr/bin:/bin:/usr/sbin:/sbin'
    if args[:1] == ['cc'] and args[1:2] in (['update'], ['upgrade'], ['install']):
        raise SetupError('受管环境固定使用 Claude Code 2.1.332，不能更新或重新安装')
    external = settings.get('external')
    network = check_listener(home, port, tools['ruby'], group, tools['nc'], external=external)
    identity = network.require()
    notice = network_notice(network.checks)
    if notice and not usage:
        print(notice, file=sys.stderr)

    if args == ['cc', 'env']:
        check_cli(tools)
        remove = sorted(k for k in os.environ.keys() - env.keys() if re.fullmatch('[a-zA-Z_][a-zA-Z_0-9]*', k))
        if remove:
            print('unset ' + ' '.join(remove))
        print('export ' + ' '.join(k + '=' + shlex.quote(v) for k, v in env.items()
                                   if k in ('CLAUDE_CONFIG_DIR', 'DISABLE_UPDATES', 'DISABLE_AUTOUPDATER') or k.upper().endswith('_PROXY')))
        return

    def recheck():
        if not offline and check_listener(home, port, tools['ruby'], group, tools['nc'], external=external).require() != identity:
            raise SetupError(NETWORK_DRIFT)

    if not offline:
        check_proxy(port, expected, tools)
    if usage:
        recheck()
        info = own_path(account, directory=True)
        if not info or info.st_mode & 0o077:
            raise SetupError('专用账号目录不可用')
        print(json.dumps({'configDir': str(account), 'port': port}))
        return
    if status:
        check_cli(tools)
        if not offline:
            recheck()
            evidence = ipv6_probe(port, tools)
            if evidence not in IPV6_SIGNALS:
                raise SetupError(IPV6_DETAILS[evidence])
            print(IPV6_DETAILS[evidence])
        recheck()
        if args[0] == 'status' and not webrtc(profile):
            raise SetupError('请核对专用浏览器的 WebRTC 防护')
        print('本机启动条件已满足，未检查公网出口。' if offline else '固定出口与配置已核对。账号请本人确认。')
        return
    if chrome:
        url = [browser_url(args[2])] if len(args) == 3 else []
        state = chrome_running(tools['ps'], profile, port)
        if state == 'different' or not webrtc(profile, seed=state == 'stopped'):
            raise SetupError('请完全退出该专用 Chrome 窗口后重试')
        recheck()
        subprocess.run([tools['open'], '-n', '-a', tools['chrome'], '--args', f'--user-data-dir={profile}',
                        f'--proxy-server={proxy_url(port)}', '--proxy-bypass-list=' + BYPASS,
                        '--force-webrtc-ip-handling-policy=' + WEBRTC, '-AppleLanguages', LANGUAGES, *url],
                       env=env, check=True, timeout=15)
        return
    account.mkdir(mode=0o700, exist_ok=True)
    if account.stat().st_mode & 0o077:
        raise SetupError('账号目录权限过宽，请检查权限（0700）')
    check_cli(tools)
    recheck()
    os.execve(tools['claude'], [tools['claude'], *args[1:]], env)


IPV6_SIGNALS = ('denied', 'closed')
IPV6_DETAILS = {
    'reachable': '专用代理返回了 IPv6 地址，出口可达。请暂停使用并核对网络。',
    'denied': '代理明确拒绝本次 IPv6 隧道请求。该信号仅适用于本次目标。',
    'closed': 'IPv6 隧道建立后连接中断，未返回地址。仅观察到断开，不能证明全面阻断。',
    'tls': 'IPv6 目标 TLS 握手或证书验证失败，无法判断出口。请核对代理与证书后重测。',
    'dns': 'IPv6 探测域名解析失败。请核对 DNS 后重测。',
    'timeout': 'IPv6 探测超时，无法判断出口。请稍后重测。',
    'unknown': 'IPv6 探测未取得有效证据。请检查专用连接后重测。',
}


def ipv6_probe(port, tools, *, web=False):
    trailer = '\n%{http_connect}:%{http_code}'
    if web:
        trailer += '\n%{num_certs}:%{time_appconnect}'
    try:
        response = subprocess.run([tools['curl'], '-q', '--noproxy', '', '--proxy', proxy_url(port), '--fail',
                                   '--silent', '--max-time', '6', '--max-filesize', '128',
                                   *(['--verbose','--show-error'] if web else []),
                                   '--write-out', trailer, 'https://api6.ipify.org'],
                                  capture_output=True, text=True, timeout=8)
    except subprocess.TimeoutExpired:
        return 'timeout'
    except (OSError, UnicodeError):
        return 'unknown'
    code = response.returncode
    output = response.stdout
    if web:
        # This narrow symptom only permits a Web comparison. It is never a runtime gate signal.
        if (code == 35 and output == '\n200:000\n0:0.000000'
                and re.search(r'(?m)^\* .*Client hello\b', response.stderr)
                and re.search(r'(?m)^\* (?:LibreSSL |OpenSSL )?SSL_connect: SSL_ERROR_SYSCALL\b', response.stderr)
                and not re.search(r'(?i)certificate|server hello|TLS alert', response.stderr)):
            return 'handshake_eof'
        if output.count('\n') >= 2:
            output = output.rsplit('\n', 1)[0]
    body, separator, status = output.rpartition('\n')
    if code == 0 and status == '200:200':
        try:
            ipaddress.IPv6Address(body.strip())
            return 'reachable'
        except ValueError:
            return 'unknown'
    # A receive error alone cannot distinguish a rejected tunnel from a broken proxy.
    if code == 56 and separator and not body:
        return {'403:000': 'denied', '200:000': 'closed'}.get(status, 'unknown')
    if code in (35, 51, 58, 59, 60, 77, 80, 82, 83, 90, 91):
        return 'tls'
    if code in (5, 6):
        return 'dns'
    return 'timeout' if code == 28 else 'unknown'


def main(settings_path, args):
    settings = json.loads(Path(settings_path).read_text())
    if not isinstance(settings, dict) or not isinstance(settings.get('name'), str) or not settings['name']:
        raise SetupError('缺少独立环境名称，请从专属入口启动')
    sys.path.insert(0, str(Path(__file__).parent))
    return isolated_main(settings, args)


if __name__ == '__main__':
    try:
        if len(sys.argv) < 2:
            raise SetupError('请从专属入口启动')
        main(sys.argv[1], sys.argv[2:])
    except SetupError as error:
        sys.exit(f'错误：{error}')
    except (OSError, ValueError, subprocess.SubprocessError):
        sys.exit('错误：本机命令或运行环境已不可用，请重新运行部署检查。')
