"""Verify the running Clash controller and correlate a fresh loopback CONNECT."""

import http.client
import importlib.util
from ipaddress import IPv4Address, ip_address, ip_network
from pathlib import Path
import re
import socket
import ssl
import threading
import subprocess
import time

from native import runtime
from native.runtime import (DEFAULT_CONTROLLER, GETCONF, PROXY_TYPES, api_get, controller_headers,
                            controller_path, runtime_checks, selected_chain)

from . import ActionRequired
from .network_catalog import LocalFiles, document


# Import the same standalone script shipped to deployed instances, never a file from state.
_spec = importlib.util.spec_from_file_location("status_panel", Path(__file__).resolve().parents[1] / "host/status-panel.py")
panel = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(panel)

DOMAIN_RULES = {'DOMAIN', 'DOMAINSUFFIX', 'DOMAINKEYWORD', 'DOMAINREGEX', 'DOMAINWILDCARD', 'GEOSITE'}
VERIFY_SECONDS = 7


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
    try:
        headers = controller_headers(secret)
    except ValueError:
        raise ActionRequired('Clash 控制器认证配置无效，请检查客户端。') from None
    try:
        path = controller_path(configured, DEFAULT_CONTROLLER, GETCONF)
    except (OSError, RuntimeError, ValueError, subprocess.SubprocessError):
        raise ActionRequired('无法确认 Clash 本机控制接口，请检查当前配置和控制器状态。') from None
    return path, headers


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
    return any(dialer_matches(row, outbound, [outbound['dialer-proxy']]) for row in rows)


def legacy_destination(meta, server):
    if not isinstance(server, str) or not server.isascii():
        return False
    address = meta.get('destinationIP')
    if address not in ('', None):
        try:
            ip_address(str(address))
        except ValueError:
            return False
        if address == server:
            return True
    # Only a matching Inner host can attest a domain. Never resolve or substitute an IP locally.
    name = server.removesuffix('.').lower()
    host = meta.get('host')
    return (isinstance(host, str) and host.isascii() and host.removesuffix('.').lower() == name
            and len(name) <= 253 and re.search('[a-z]', name) is not None
            and all(re.fullmatch(r'[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?', part) for part in name.split('.')))


def dialer_matches(row, outbound, expected, *, legacy=False):
    meta = row['metadata']
    if (meta.get('type') != 'Inner' or row.get('chains') != expected
            or str(meta.get('destinationPort')) != str(outbound['port'])):
        return False
    if legacy:
        udp = outbound['type'].lower() in ('wireguard', 'hysteria2', 'hysteria', 'tuic')
        return meta.get('network') == ('udp' if udp else 'tcp') and legacy_destination(meta, outbound['server'])
    return (meta.get('destinationIP') == outbound['server']
            and meta.get('network') == ('udp' if outbound['type'] in ('wireguard', 'hysteria2') else 'tcp'))


IPV4_HOST = 'api.ipify.org'
GROUP_TYPES = ('selector', 'urltest', 'fallback', 'loadbalance')


def host_connection(rows, source, port, listener, chain, leaf, outbound, *, legacy=False):
    # Correlate by the socket we still own, never by a matching hostname or public IP alone.
    matches = []
    for record in rows:
        meta = record.get('metadata', {})
        if (meta.get('network') == 'tcp' and meta.get('sourceIP') == meta.get('inboundIP') == '127.0.0.1'
                and str(meta.get('sourcePort')) == str(source) and str(meta.get('inboundPort')) == str(port)):
            matches.append(record)
    if len(matches) != 1:
        return 'unknown'
    record, = matches
    meta = record['metadata']
    checks = [(meta.get('type'), 'HTTPS'), (meta.get('host'), IPV4_HOST),
              (str(meta.get('destinationPort') or ''), '443'),
              (meta.get('specialProxy'), listener['proxy']), (record.get('chains'), chain[:leaf + 1][::-1])]
    if listener.get('name'):
        checks.append((meta.get('inboundName'), listener['name']))
    if any(value and value != wanted for value, wanted in checks):
        return 'fail'
    if not listener.get('name') or any(not value for value, _ in checks):
        return 'unknown'
    # Inner records corroborate the selected dialer but have no parent connection ID.
    if leaf + 1 < len(chain):
        if not outbound or outbound.get('dialer-proxy') != chain[leaf + 1]:
            return 'unknown'
        if not any(dialer_matches(row, outbound, chain[leaf + 1:][::-1], legacy=legacy) for row in rows):
            return 'unknown'
    return 'pass'


def read_ipv4(tls):
    tls.sendall(b'GET / HTTP/1.1\r\nHost: api.ipify.org\r\nConnection: close\r\n\r\n')
    with http.client.HTTPResponse(tls) as response:
        response.begin()
        if response.status != 200:
            raise ValueError
        data = response.read(129)
        if len(data) > 128 or response.length:
            raise ValueError
        return IPv4Address(data.decode('ascii').strip())


def host_ipv4(home, port, group, pid, expected, *, external=None):
    """Hold one verified TLS stream open across correlation and measurement."""
    path, warning = 'unknown', False
    try:
        keys = {}
        if external:
            *_, route, configured, secret, dialers, listener = runtime.read_listener(
                home, port, '/usr/bin/ruby', group, keys, external=external)
        else:
            *_, route, configured, secret, dialers, listener = runtime.read_listener(home, port, '/usr/bin/ruby', group)
        endpoint = controller_path(configured)
        headers = controller_headers(secret if secret is not None else '')
        proxies = api_get(endpoint, headers, '/proxies', pid=pid)['proxies']
        selected = selected_chain(proxies, group, route, dialers, keys[None] if external else None)
        if not selected:
            return 'fail', None, False
        chain = [name for name, _ in selected]
        leaf = next(i for i, (_, (kind, _)) in enumerate(selected) if kind not in GROUP_TYPES)
        wireguard = selected[leaf][1][0] == 'wireguard'
        outbound = route[1] if route else {}
        if not route and (wireguard or leaf + 1 < len(chain)):
            try:
                config = document(LocalFiles(home / runtime.CLASH_DIR).read(Path('clash-verge.yaml')))
                nodes = [node for node in config.get('proxies', []) if node.get('name') == chain[leaf]]
                if len(nodes) == 1:
                    outbound = nodes[0]
            except runtime.NETWORK_ERRORS:
                pass  # Missing legacy details cannot attest a dialer or remote DNS.
        resolvers = outbound.get('dns')
        warning = wireguard and not (outbound.get('remote-dns-resolve') is True and isinstance(resolvers, list)
                                     and resolvers and all(isinstance(v, str) and v.strip() for v in resolvers))
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        context.load_verify_locations(cafile='/etc/ssl/cert.pem')
        if runtime.listener_owner(home, port)[0] != pid:
            return 'fail', None, warning
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as raw, raw.dup() as guard:
            raw.settimeout(4)
            raw.connect(('127.0.0.1', port))
            source = raw.getsockname()[1]
            def expire():
                try:
                    guard.shutdown(socket.SHUT_RDWR)
                except OSError:
                    pass
            timer = threading.Timer(10, expire)
            timer.start()
            try:
                raw.sendall(b'CONNECT api.ipify.org:443 HTTP/1.1\r\nHost: api.ipify.org:443\r\n\r\n')
                if not read_connect_header(raw):
                    return path, None, warning
                with context.wrap_socket(raw, server_hostname=IPV4_HOST) as tls:
                    rows = api_get(endpoint, headers, '/connections', pid=pid)['connections']
                    path = host_connection(rows or [], source, port, listener, chain, leaf, outbound, legacy=route is None)
                    if path == 'fail':
                        return path, None, warning
                    measured = read_ipv4(tls)
                    return path, measured if expected is None else measured == expected, warning
            finally:
                timer.cancel()
    except runtime.ListenerConflict:
        return 'fail', None, warning
    except runtime.NETWORK_ERRORS + (runtime.SetupError,):
        return path, None, warning


def verify_connection(root, port, target, target_port, chain, proxy, *, route=None, host_pid=None):
    endpoint, headers = controller_endpoint(root, proxy, route)
    route_error = 'Clash 生效的监听或首跳规则与预览不符，请重新加载当前订阅并保持规则模式。'
    try:
        config = api_get(endpoint, headers, '/configs', pid=host_pid)
        rules = api_get(endpoint, headers, '/rules', pid=host_pid)['rules']
        proxies = api_get(endpoint, headers, '/proxies', pid=host_pid)['proxies']
        if host_pid is not None:
            if not route or not all(runtime_checks(config, port).values()):
                raise ActionRequired(route_error)
            if not selected_chain(proxies, route['proxy-groups']['name'], [proxy, route['proxies']]):
                raise ActionRequired('专用代理组或中转已变化，请重新检查当前选择。')
        elif config.get('mode') != 'rule' or not active_chain(proxies, chain, proxy['type']):
            raise ActionRequired(route_error)
        if route:
            outbound = route['proxies']
            group = route['proxy-groups']['name']
            if host_pid is None and not active_chain(proxies, [group, outbound['name']], outbound['type']):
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
                rows = api_get(endpoint, headers, '/connections', timeout=min(remaining, 2), pid=host_pid)['connections']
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
