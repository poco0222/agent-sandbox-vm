"""Verify the running Clash controller and correlate a fresh loopback CONNECT."""

import http.client
import importlib.util
from ipaddress import ip_address, ip_network
import json
import os
from pathlib import Path
import re
import socket
import stat
import subprocess
import time

from . import ActionRequired
from .network_catalog import LocalFiles, document


# Import the same standalone script shipped to deployed instances, never a file from state.
_spec = importlib.util.spec_from_file_location("status_panel", Path(__file__).resolve().parents[1] / "host/status-panel.py")
panel = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(panel)

API_LIMIT = 8 * 1024 * 1024
DOMAIN_RULES = {'DOMAIN', 'DOMAINSUFFIX', 'DOMAINKEYWORD', 'DOMAINREGEX', 'DOMAINWILDCARD', 'GEOSITE'}
PROXY_TYPES = {'ss': 'shadowsocks', 'ssr': 'shadowsocksr', 'http': 'http', 'socks5': 'socks5'}
VERIFY_SECONDS = 7
DEFAULT_CONTROLLER = f'/var/run/clash-verge-service/users/{os.getuid()}/verge-mihomo.sock'
GETCONF = '/usr/bin/getconf'


def service_placeholder(path):
    # Verge service mode leaves only this exact macOS per-user placeholder absent. Ignore TMPDIR.
    if path.name != 'verge-mihomo.sock':
        return False
    temp = Path(subprocess.check_output([GETCONF, 'DARWIN_USER_TEMP_DIR'], text=True, timeout=2,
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
    def __init__(self, path, timeout):
        super().__init__('localhost', timeout=timeout)
        self.path = path

    def connect(self):
        connection = socket.socket(socket.AF_UNIX)
        try:
            connection.settimeout(self.timeout)
            before = controller_socket(self.path)
            connection.connect(os.fspath(self.path))
            if not os.path.samestat(before, self.path.lstat()):
                raise OSError
        except OSError:
            connection.close()
            raise
        self.sock = connection


def controller_endpoint(root, proxy, route=None):
    config = document(LocalFiles(root).read(Path('clash-verge.yaml')))
    rendered = config.get('proxies')
    if not isinstance(rendered, list) or [row for row in rendered if isinstance(row, dict) and
                                         row.get('name') == proxy['name']] != [proxy]:
        raise ActionRequired('Clash 生效配置中的节点与预览不符，请重新加载当前订阅。')
    for key, entry in (route or {}).items():
        rows = config.get(key)
        if not isinstance(rows, list) or [row for row in rows if isinstance(row, dict) and
                                          row.get('name') == entry['name']] != [entry]:
            raise ActionRequired('Clash 专用监听或双跳配置发生变化，请重新加载当前订阅。')
    configured = config.get('external-controller-unix', DEFAULT_CONTROLLER)
    secret = config.get('secret') or ''
    if not isinstance(secret, str) or len(secret) > 4096 or not secret.isascii() or (secret and not secret.isprintable()):
        raise ActionRequired('Clash 控制器认证配置无效，请检查客户端。')
    try:
        if not isinstance(configured, str) or re.search(r'[\x00-\x1f\x7f]', configured):
            raise ValueError
        path = Path(configured)
        if not path.is_absolute() or '..' in path.parts:
            raise ValueError
        try:
            controller_socket(path)
        except FileNotFoundError:
            if configured == DEFAULT_CONTROLLER or not service_placeholder(path):
                raise
            path = Path(DEFAULT_CONTROLLER)
            controller_socket(path)
    except (OSError, RuntimeError, ValueError, subprocess.SubprocessError):
        raise ActionRequired('无法确认 Clash 本机控制接口，请检查当前配置和控制器状态。') from None
    return path, {'Authorization': f'Bearer {secret}'} if secret else {}


def api_get(path, headers, endpoint, timeout=2):
    connection = UnixHTTP(path, timeout)
    try:
        connection.request('GET', endpoint, headers=headers)
        response = connection.getresponse()
        data = response.read(API_LIMIT + 1)
        if response.status != 200 or len(data) > API_LIMIT:
            raise ValueError
        result = json.loads(data)
        if not isinstance(result, dict):
            raise ValueError
        return result
    finally:
        connection.close()


def precise_rule(rules, ip, proxy):
    address = ip_address(ip)
    for rule in rules:
        kind, payload, target = (rule[k] for k in ('type', 'payload', 'proxy'))
        extra = rule.get('extra', {})
        if extra is None:
            extra = {}
        if type(extra.get('disabled', False)) is not bool:
            return False
        if extra.get('disabled'):
            continue
        kind = kind.upper().replace('-', '')
        if kind in DOMAIN_RULES:
            continue
        if kind in ('IPCIDR', 'IPCIDR6'):
            network = ip_network(payload, strict=False)
            if address not in network:
                continue
            return kind == 'IPCIDR' and payload == f'{ip}/32' and target == proxy
        if kind == 'GEOIP' and payload.upper() in ('LAN', 'PRIVATE') and address.is_global:
            continue
        return False
    return False


def active_chain(proxies, expected, kind):
    for index, name in enumerate(expected):
        node = proxies[name]
        proxy_type = node['type'].lower().replace('-', '')
        if index + 1 == len(expected):
            return proxy_type == PROXY_TYPES.get(kind, kind.replace('-', ''))
        if proxy_type != 'selector' or node.get('now') != expected[index + 1] or node.get('all') != [expected[index + 1]]:
            return False
    return False


def connection_matches(item, local_port, inbound_port, ip, destination_port):
    metadata = item.get('metadata', {})
    return (metadata.get('sourceIP') == '127.0.0.1' and str(metadata.get('sourcePort')) == str(local_port)
            and metadata.get('inboundIP') == '127.0.0.1' and str(metadata.get('inboundPort')) == str(inbound_port)
            and metadata.get('network') == 'tcp' and metadata.get('type') == 'HTTPS'
            and (metadata.get('destinationIP') == ip or (not metadata.get('destinationIP') and metadata.get('host') == ip))
            and str(metadata.get('destinationPort')) == str(destination_port))


def read_connect_header(probe):
    data = bytearray()
    while b'\r\n\r\n' not in data and len(data) < 8192:
        chunk = probe.recv(1024)
        if not chunk:
            break
        data.extend(chunk)
    return b'\r\n\r\n' in data and re.match(rb'HTTP/1\.[01] 200(?: |\r\n)', data)


def dedicated_matches(record, rows, route):
    meta = record['metadata']
    listener, outbound = route['listeners'], route['proxies']
    if (meta.get('inboundName') != listener['name'] or meta.get('specialProxy') != listener['proxy']
            or record.get('chains') != [outbound['name'], listener['proxy']]):
        return False
    # Mihomo reports the underlying dialer as a separate Inner connection.
    for row in rows:
        meta = row['metadata']
        if (meta.get('type') == 'Inner' and meta.get('destinationIP') == outbound['server']
                and str(meta.get('destinationPort')) == str(outbound['port'])
                and meta.get('network') == ('udp' if outbound['type'] in ('wireguard', 'hysteria2') else 'tcp')
                and row.get('chains') == [outbound['dialer-proxy']]):
            return True
    return False


def verify_connection(root, port, target, target_port, chain, proxy, *, route=None):
    endpoint, headers = controller_endpoint(root, proxy, route)
    route_error = 'Clash 生效的监听或首跳规则与预览不符，请重新加载当前订阅并保持规则模式。'
    try:
        config = api_get(endpoint, headers, '/configs')
        rules = api_get(endpoint, headers, '/rules')['rules']
        proxies = api_get(endpoint, headers, '/proxies')['proxies']
        if config.get('mode') != 'rule' or not active_chain(proxies, chain, proxy['type']):
            raise ActionRequired(route_error)
        if route:
            outbound = route['proxies']
            group = route['proxy-groups']['name']
            if not active_chain(proxies, [group, outbound['name']], outbound['type']):
                raise ActionRequired(route_error)
        elif port not in (config.get('mixed-port'), config.get('port')):
            raise ActionRequired(route_error)
        if (not route or group.startswith('asvm-udp-')) and (
                not isinstance(rules, list) or not precise_rule(rules, target, chain[0])):
            raise ActionRequired(route_error)
        if route:
            target, target_port = '1.1.1.1', 443
    except ActionRequired:
        raise
    except (OSError, ValueError, AttributeError, KeyError, TypeError, http.client.HTTPException):
        raise ActionRequired('无法核实 Clash 本机控制器，请检查是否已加载当前订阅。') from None

    try:
        with socket.create_connection(('127.0.0.1', port), timeout=3) as probe:
            local_port = probe.getsockname()[1]
            authority = f'{target}:{target_port}'
            probe.sendall(f'CONNECT {authority} HTTP/1.1\r\nHost: {authority}\r\n\r\n'.encode('ascii'))
            if not read_connect_header(probe):
                raise ActionRequired('Clash 的本机 HTTP 监听未接受探测，请检查监听和本机代理认证。')
            deadline = time.monotonic() + VERIFY_SECONDS
            while (remaining := deadline - time.monotonic()) > 0:
                rows = api_get(endpoint, headers, '/connections', timeout=min(remaining, 2))['connections']
                if rows is None:
                    rows = []
                if not isinstance(rows, list):
                    raise ValueError
                matching = [row for row in rows if connection_matches(row, local_port, port, target, target_port)]
                if matching:
                    record = matching[0]
                    if route:
                        if len(matching) == 1 and dedicated_matches(record, rows, route):
                            return
                        raise ActionRequired('未能核实专用入口的实际双跳链路，请检查首跳和落地节点。')
                    if (len(matching) != 1 or record.get('chains') != chain[::-1]
                            or record.get('rule', '').upper().replace('-', '') != 'IPCIDR'
                            or record.get('rulePayload') != f'{target}/32'):
                        raise ActionRequired('实测连接的首跳与所选节点不一致，请检查落地规则并重新加载 Clash。')
                    return
                time.sleep(min(0.12, remaining))
    except ActionRequired:
        raise
    except (OSError, ValueError, AttributeError, KeyError, TypeError, http.client.HTTPException):
        raise ActionRequired('无法实测宿主首跳，请检查本机监听和落地服务，再继续部署。') from None
    raise ActionRequired('未观察到本次探测经所选节点连接落地端口，请检查首跳节点和落地服务。')
