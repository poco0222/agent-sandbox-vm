"""Read concrete subscription nodes from bounded local YAML and provider caches."""

from __future__ import annotations

from base64 import b64decode
from collections import Counter
from hashlib import md5, sha256
from ipaddress import ip_interface, ip_network
import json
import os
from pathlib import Path
import re
import stat
import subprocess
from uuid import UUID

from native.runtime import CLASH_DIR

from . import ActionRequired as SetupError


PARSER = Path(__file__).with_name('network_merge.rb')
LIMIT = 8 * 1024 * 1024
DIRECTORY_FLAGS = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
REQUIRED_FIELDS = {
    'ss': ('cipher',), 'ssr': ('cipher', 'password', 'obfs', 'protocol'),
    'vmess': ('uuid', 'cipher'), 'vless': ('uuid',), 'trojan': ('password',),
    'hysteria': ('up', 'down'), 'hysteria2': ('password',), 'tuic': (),
    'socks5': (), 'http': (), 'snell': ('psk',), 'ssh': ('username',),
    'mieru': ('transport', 'username', 'password'), 'anytls': ('password',),
    'wireguard': ('private-key',),
}
VMESS_CIPHERS = {'auto', 'none', 'zero', 'aes-128-gcm', 'chacha20-poly1305'}
SS_CIPHERS = frozenset(
    f'{family}-{size}-{mode}' for family, sizes, modes in (
        ('aes', (128, 192, 256), ('ctr', 'cfb', 'gcm', 'ccm')),
        ('aes', (128, 256), ('gcm-siv',)),
        ('lea', (128, 192, 256), ('gcm',)),
    ) for size in sizes for mode in modes
) | {'chacha20', 'xchacha20', 'chacha20-ietf', 'chacha20-ietf-poly1305', 'xchacha20-ietf-poly1305',
     'chacha8-ietf-poly1305', 'xchacha8-ietf-poly1305', 'rabbit128-poly1305', 'aegis-128l', 'aegis-256',
     'aez-384', 'deoxys-ii-256-128', 'rc4-md5', 'none', '2022-blake3-aes-128-gcm',
     '2022-blake3-aes-256-gcm', '2022-blake3-chacha20-poly1305'}
RESERVED = frozenset(('DIRECT', 'REJECT', 'REJECT-DROP', 'COMPATIBLE', 'PASS', 'GLOBAL', 'MATCH'))


class LocalFiles:
    def __init__(self, base):
        self.base = base
        self.remaining = 32 * 1024 * 1024
        self.snapshots = {}

    def read(self, relative):
        directory = None
        try:
            path = self.base / relative
            anchor = Path(path.anchor)
            directory = os.open(anchor, DIRECTORY_FLAGS)
            for part in path.relative_to(anchor).parts[:-1]:
                child = os.open(part, DIRECTORY_FLAGS, dir_fd=directory)
                os.close(directory)
                directory = child
            fd = os.open(relative.name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=directory)
            with os.fdopen(fd, 'rb') as file:
                info = os.fstat(file.fileno())
                if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_nlink != 1:
                    raise SetupError('订阅或缓存必须是当前用户拥有的普通文件')
                limit = min(self.remaining, LIMIT)
                if info.st_size > limit or len(data := file.read(limit + 1)) > limit:
                    raise SetupError('订阅或 provider 缓存超过离线读取限制')
        except FileNotFoundError:
            data = None
        except OSError:
            raise SetupError('无法安全读取订阅或缓存，请检查路径、权限与符号链接') from None
        finally:
            if directory is not None:
                os.close(directory)
        self.remaining -= len(data or b'')
        key = relative.as_posix()
        digest = sha256(data).hexdigest() if data is not None else None
        if self.snapshots.setdefault(key, digest) != digest:
            raise SetupError('订阅或缓存在检查期间变化，请重新检测')
        return data


def helper(mode, data, *arguments, cwd=None):
    try:
        result = subprocess.run(['/usr/bin/ruby', str(PARSER), mode, *map(os.fspath, arguments)],
                                input=data, timeout=20, capture_output=True, cwd=cwd,
                                env={'PATH': '/usr/bin:/bin', 'LANG': 'en_US.UTF-8', 'HOME': os.fspath(cwd or '/')})
        if result.returncode == 0:
            return json.loads(result.stdout)
    except (OSError, ValueError, subprocess.SubprocessError):
        raise SetupError('无法离线解析 Clash 配置，请检查订阅格式或 Ruby 工具') from None
    errors = result.stderr.decode('utf-8', 'replace').splitlines()
    if len(errors) == 1 and errors[0].startswith('ASVM: '):
        raise SetupError(errors[0][6:])
    raise SetupError('无法离线解析 Clash 配置，请检查订阅格式或 Ruby 工具')


def document(data):
    return helper('parse', data) if data is not None else {}


def source_id(kind, identity):
    return kind + '-' + sha256(identity.encode()).hexdigest()[:24]


def active_subscription(files):
    registry = document(files.read(Path('profiles.yaml')))
    uid, items = registry.get('current'), registry.get('items', [])
    if not isinstance(uid, str) or not isinstance(items, list):
        return None
    matches = [item for item in items if isinstance(item, dict) and item.get('uid') == uid]
    if len(matches) != 1:
        return None
    item = matches[0]
    name = item.get('file')
    if (item.get('type') not in ('local', 'remote') or not isinstance(name, str)
            or not re.fullmatch(r'[\w. -]+\.[a-zA-Z\d]+', name)):
        return None
    return source_id('clash', uid), document(files.read(Path('profiles') / name))


def cache_reference(provider):
    raw = provider.get('path')
    url = provider.get('url')
    if not raw and provider.get('type') == 'http' and isinstance(url, str) and url:
        raw = 'proxies/' + md5(url.encode(), usedforsecurity=False).hexdigest()
    if not isinstance(raw, str) or not raw:
        return None
    path = Path(raw)
    if (path.is_absolute() or not path.parts or '..' in path.parts or '\\' in raw
            or any(ord(char) < 32 or ord(char) == 127 for char in raw)
            or path.parts[0].casefold() in {'profiles', 'profiles.yaml', 'clash-verge.yaml', 'config.yaml', 'verge.yaml', 'dns_config.yaml'}):
        raise SetupError('provider 缓存路径须位于订阅目录内，并指向独立缓存文件')
    return path


def nonempty(value):
    return (isinstance(value, str) and bool(value.strip())) or type(value) is int


def valid_ranges(value):
    if not isinstance(value, str) or not re.fullmatch(r'\d{1,5}(?:-\d{1,5})?(?:,\d{1,5}(?:-\d{1,5})?)*', value):
        return False
    for pair in value.split(','):
        bounds = pair.split('-')
        if not 1 <= int(bounds[0]) <= int(bounds[-1]) <= 65535:
            return False
    return True


def endpoint(row, range_field=None):
    server, port = row.get('server'), row.get('port')
    return (isinstance(server, str) and bool(re.fullmatch(r'[A-Za-z0-9_.:\[\]-]{1,253}', server))
            and (type(port) is int and 0 < port < 65536 or
                 range_field is not None and (port is None or type(port) is int and port == 0)
                 and valid_ranges(row.get(range_field))))


def valid_auth(row, kind):
    if not all(nonempty(row.get(field)) for field in REQUIRED_FIELDS[kind]):
        return False
    value = row.get('password')
    if kind == 'ss':
        cipher = row['cipher']
        if cipher not in SS_CIPHERS or (not nonempty(value) and not (cipher == 'none' and value == '')):
            return False
        if row.get('plugin') == 'obfs':
            options = row.get('plugin-opts')
            if not isinstance(options, dict) or options.get('mode') not in ('http', 'tls'):
                return False
        if cipher.startswith('2022-'):
            size = 16 if cipher == '2022-blake3-aes-128-gcm' else 32
            try:
                return all(len(b64decode(key, validate=True)) == size for key in str(value).split(':'))
            except ValueError:
                return False
    elif kind == 'vmess':
        alter_id = row.get('alterId')
        # Mihomo parses strings with base 0, so padded digits must mean the same in octal and decimal.
        if isinstance(alter_id, str) and re.fullmatch(r'0+[0-7]?|[1-9][0-9]{0,4}', alter_id):
            alter_id = int(alter_id.lstrip('0') or '0')
        return type(alter_id) is int and 0 <= alter_id <= 65535 and str(row['cipher']).lower() in VMESS_CIPHERS
    elif kind in ('http', 'socks5'):
        username = row.get('username')
        return (username in (None, '') and value in (None, '')) or (nonempty(username) and nonempty(value))
    elif kind == 'ssh':
        return nonempty(value) or nonempty(row.get('private-key'))
    elif kind == 'tuic':
        if nonempty(row.get('token')):
            return True
        try:
            return UUID(str(row.get('uuid'))).int != 0 and nonempty(value)
        except ValueError:
            return False
    elif kind == 'hysteria':
        if row.get('auth'):
            try:
                return bool(b64decode(str(row['auth']), validate=True))
            except ValueError:
                return False
    elif kind == 'hysteria2':
        return not row.get('obfs') or nonempty(row.get('obfs-password'))
    elif kind == 'mieru':
        return row['transport'] in ('TCP', 'UDP') and not (row.get('port') and row.get('port-range'))
    return True


def wireguard_node(row):
    peers = row.get('peers') or [row]
    if not isinstance(peers, list) or not all(isinstance(peer, dict) and endpoint(peer) for peer in peers):
        return False
    try:
        addresses = [ip_interface(row[key]).version == version for key, version in (('ip', 4), ('ipv6', 6)) if row.get(key)]
        keys = [row['private-key']]
        for peer in peers:
            keys.append(peer['public-key'])
            if peer.get('pre-shared-key'):
                keys.append(peer['pre-shared-key'])
            if peer is not row and (
                not isinstance(peer.get('allowed-ips'), list) or not peer['allowed-ips']
                or not all(ip_network(address, strict=False) for address in peer['allowed-ips'])
            ):
                return False
        return bool(addresses) and all(addresses) and all(len(b64decode(key, validate=True)) == 32 for key in keys)
    except (ValueError, TypeError, KeyError):
        return False


def concrete(row):
    if not isinstance(row, dict):
        return False
    name, kind = row.get('name'), row.get('type')
    if not (isinstance(name, str) and 0 < len(name) <= 160 and name == name.strip()
            and all(char.isprintable() for char in name) and not any(x in name for x in (',', '://', '?', '\\'))
            and name.upper() not in RESERVED
            and not re.match(r'^(?:剩余流量|套餐余量|流量重置|到期时间|距离下次重置|订阅到期|官网地址|Traffic remaining|Expiration date)', name, re.I)
            and isinstance(kind, str) and kind in REQUIRED_FIELDS and not row.get('dialer-proxy')
            and valid_auth(row, kind)):
        return False
    if kind == 'wireguard':
        return wireguard_node(row)
    range_fields = {'hysteria': 'ports', 'hysteria2': 'ports', 'mieru': 'port-range'}
    return endpoint(row, range_fields.get(kind))


def proxy_nodes(config, files):
    rows = list_items(config.get('proxies'))
    providers = config.get('proxy-providers') or {}
    if not isinstance(providers, dict) or len(providers) > 64:
        raise SetupError('proxy-provider 配置无效或超过离线读取限制')
    for provider in providers.values():
        if not isinstance(provider, dict) or provider.get('dialer-proxy'):
            continue
        kind = provider.get('type')
        if kind not in ('file', 'http', 'inline'):
            continue
        path = cache_reference(provider) if kind != 'inline' else None
        cached = document(files.read(path)) if path is not None else {}
        members = list_items(cached.get('proxies', provider.get('payload')))
        override = provider.get('override') or {}
        if not isinstance(override, dict) or override.get('dialer-proxy') or override.get('proxy-name'):
            continue
        try:
            include = re.compile(provider.get('filter') or '')
            exclude = re.compile(provider['exclude-filter']) if provider.get('exclude-filter') else None
            excluded_types = (provider.get('exclude-type') or '').split('|')
        except (re.error, TypeError, AttributeError):
            continue
        options = {key: override[key] for key in ('tfo', 'mptcp', 'udp', 'udp-over-tcp', 'up', 'down',
                   'skip-cert-verify', 'interface-name', 'routing-mark', 'ip-version') if key in override}
        prefix, suffix = override.get('additional-prefix', ''), override.get('additional-suffix', '')
        if not isinstance(prefix, str) or not isinstance(suffix, str):
            continue
        # Evaluate provider regexes in the bounded Ruby parser, away from the web process.
        names = [item['name'] for item in members if concrete(item) and item['type'] not in excluded_types]
        filters = helper('filter', json.dumps([include.pattern, exclude.pattern if exclude else '', names]).encode()) if names and (include.pattern or exclude) else names
        accepted = set(filters)
        rows += [dict(item, **options, name=prefix + item['name'] + suffix) for item in members
                 if concrete(item) and item['name'] in accepted and item['type'] not in excluded_types]
    groups = {group.get('name') for group in list_items(config.get('proxy-groups'))
              if isinstance(group, dict) and isinstance(group.get('name'), str)}
    real = [row for row in rows if concrete(row) and row['name'] not in groups]
    counts = Counter(row['name'] for row in real)
    return {row['name']: row for row in real if counts[row['name']] == 1}


def list_items(items):
    if items is None:
        return []
    if not isinstance(items, list) or len(items) > 20000:
        raise SetupError('订阅节点列表无效或超过离线读取限制')
    return items.copy()


def catalog_sources(subscription_file=None):
    home = Path.home().resolve()
    root = home / CLASH_DIR
    local_sources = []
    active_error = None
    try:
        clash = LocalFiles(root)
        active = active_subscription(clash)
        if active is not None:
            identity, config = active
            nodes = proxy_nodes(config, clash)
            if nodes:
                local_sources.append((identity, 'Clash Verge 当前订阅', nodes, tuple(clash.snapshots.items())))
    except SetupError as error:
        active_error = error
    if subscription_file is not None:
        try:
            path = Path(subscription_file).expanduser()
            if (not path.is_absolute() or '..' in path.parts or not path.name
                    or any(ord(char) < 32 or ord(char) == 127 for char in os.fspath(path))):
                raise ValueError
        except (TypeError, ValueError, RuntimeError):
            raise SetupError('请使用有效的本地订阅文件绝对路径') from None
        external = LocalFiles(path.parent)
        raw = external.read(Path(path.name))
        if raw is None:
            raise SetupError('未找到指定的订阅文件，请检查路径后重新检测')
        nodes = proxy_nodes(document(raw), external)
        if nodes:
            local_sources.append((source_id('file', str(path)), '指定订阅文件', nodes, ()))
        else:
            raise SetupError('指定的订阅文件没有可用的实际代理节点，请检查 provider 缓存后重新检测')
    if not local_sources:
        if active_error is not None:
            raise active_error
        raise SetupError('未找到已有兼容订阅中的实际代理节点，请在 Clash Verge 选择订阅、准备 provider 缓存，或指定本地订阅文件后重新检测')
    return local_sources
