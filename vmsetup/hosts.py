"""Host environment inventory. Keep raw network documents and expected addresses off the wire."""
from collections import Counter
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import socket
import subprocess

from native import environments as envs, install, links, network_setup as clash, runtime
from . import engine, guest, instances, network, network_catalog as catalog


class Problem(Exception):
    """Static, public guidance only."""


RULE_FIX = '在 Clash Verge 选择规则模式，将完整的 Anthropic 拒绝规则置于分流之前，保存并重载。'
SOURCE_FIX = '先在 Clash Verge 导入订阅，选为当前配置，更新节点缓存并重载。使用自定义覆写脚本时请改选可离线核对的订阅。'
INVALID = (OSError, ValueError, TypeError, IndexError, KeyError, AttributeError, RuntimeError, runtime.SetupError,
           subprocess.SubprocessError)


def reserved():
    home = Path.home().resolve()
    result = guest.reserved_ports()
    for target in instances.discover()[0].values():
        values = instances.profile(target.directory / 'env.sh', home)
        result.update(int(values[key]) for key in (*engine.GUEST_PORTS, 'ORCA_PORT', 'HOST_PROXY_PORT') if key in values)
    return result


def group_options(*, allow_empty=False):
    home = Path.home().resolve()
    try:
        root = clash.clash_root(home / runtime.CLASH_DIR)
        info = catalog.helper('host-options', b'', root)
        data = info['candidate']
        files = catalog.LocalFiles(root)
        nodes = catalog.proxy_nodes(data, files)
        groups = data.get('proxy-groups', [])
        counts = Counter(r['name'] for r in groups)
        names = {p.get('name') for p in data.get('proxies', [])}
        providers = {key for key, value in data.get('proxy-providers', {}).items()
                     if catalog.proxy_nodes({'proxy-providers': {key: value}}, files)}
        choices = {}
        for row in groups:
            name = row['name']
            if (not isinstance(name, str) or not name.strip() or len(name) > 512 or name.upper() in catalog.RESERVED
                    or counts[name] != 1 or name in names or re.search(r'[\x00-\x1f\x7f-\x9f]', name)
                    or row.get('type') not in ('select', 'url-test', 'fallback', 'load-balance', 'relay')):
                continue
            choices[name] = row
        reachable = set(nodes)
        for proxy in data.get('proxies', []):
            if (proxy.get('name', '').startswith('asvm-host-') and proxy.get('dialer-proxy') in nodes
                    and proxy.get('type') in network.PROXY_OPTIONS):
                reachable.add(proxy['name'])
        for _ in range(16):
            before = len(reachable)
            for name, row in choices.items():
                if (reachable.intersection(row.get('proxies', [])) or providers.intersection(row.get('use', []))
                        or nodes and any(row.get(k) is True for k in ('include-all', 'include-all-proxies', 'include-all-providers'))):
                    reachable.add(name)
            if len(reachable) == before:
                break
        options = {sha256((info['active'] + name).encode()).hexdigest(): name
                   for name in choices if name in reachable}
        fingerprint = sha256(repr((info['snapshots'], files.snapshots)).encode()).digest()
    except INVALID:
        raise Problem(SOURCE_FIX) from None
    if not options and not allow_empty:
        raise Problem('当前订阅没有可用的代理组。请在订阅中创建一个选择组，加入可用节点，保存并重载后再检测。')
    return options, data, fingerprint


def claimed_ports(data):
    result = {int(data[key]) for key in ('port', 'socks-port', 'mixed-port', 'redir-port', 'tproxy-port')
              if data.get(key)}
    for address in [data.get('external-controller'), data.get('external-controller-tls'),
                    (data.get('dns') or {}).get('listen')]:
        if address and ':' in address:
            result.add(int(address.rsplit(':', 1)[1]))
    for row in data.get('listeners') or []:
        for block in str(row['port']).split(','):
            low, _, high = block.partition('-')
            first, last = int(low), int(high or low)
            if not 0 < first <= last <= 65535:
                raise ValueError
            result.update(range(first, last + 1))
    return result


def available(port):
    if not guest._port_free(port):
        return False
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
            probe.bind(('127.0.0.1', port))
        return True
    except OSError:
        return False


LEGACY_FIELDS = {
    'RES_PROXY_HOST', 'RES_PROXY_PORT', 'RES_PROXY_USER', 'RES_PROXY_PASS', 'RES_PROXY_NAME',
    'RES_PROXY_IPV4', 'TRANSIT_GROUP_NAME', 'TRANSIT_PROXIES', 'TRANSIT_REGEX',
    'CLAUDE_GROUP_NAME', 'DEFAULT_PROXY_GROUP',
}


def legacy_reservations(home):
    # Only data for conflict checks, never source a file or execute an existing launcher.
    entry = home / 'DevTools/tools/claude-env-kit/bin/claude-env'
    configs = {home / '.config/claude-env-kit/config.env',
               install.SOURCE.parent.parent / 'claude-env-kit/config.local.env'}
    try:
        runtime.home_dir(entry.parent, home)
        if runtime.own_path(entry, directory=False):
            with entry.open('rb') as handle:
                header = handle.readline(64), handle.readline(128)
                marker = handle.readline(8192)
            if header == (b'#!/bin/sh\n', (install.MARKER + '\n').encode()) and marker.startswith(b'# '):
                configs.add(runtime.clean_path(json.loads(marker[2:])))
    except INVALID:
        pass
    for path in configs:
        try:
            if not runtime.file_stat(path) or runtime.contains(install.SOURCE.parent, path.resolve()):
                continue
            values = runtime.config_values(path, home, ignored=LEGACY_FIELDS)
            port, _ = runtime.proxy_settings(values.get('LOCAL_PROXY_PORT') or '17898', values.get('EXPECTED_EXIT_IP', ''))
            profile, app = runtime.chrome_paths(values, home)
            yield port, (profile, app, path)
        except INVALID:
            continue


def select(request):
    home = Path.home().resolve()
    host = envs.managed(home, request['name'])
    try:
        host.inspect()
        owner = host.ownership()
        if bool(owner) != request['resume']:
            raise Problem('该环境已存在，请从列表继续部署。' if owner else '未找到原部署记录，请刷新环境列表。')
        profile, account, app = runtime.isolated_paths(home, host.name)
        claimed = reserved()
        reservations = list(legacy_reservations(home))
        for other in envs.discover(home):
            if other == host:
                continue
            if other.kind == 'managed':
                install.private_dir(other.config.parent, home)
                install.private_dir(other.state, home)
                other_owner = other.ownership()
                if other_owner:
                    claimed.add(other_owner['port'])
            if not runtime.file_stat(other.config):
                continue
            other_profile, other_account, other_app, port, *_ = other.data()
            reservations.append((port, (other_profile, other_account, other_app, other.config)))
        for port, paths in reservations:
            claimed.add(port)
            if any(runtime.contains(left, right) or runtime.contains(right, left)
                   for left in (profile, account, app, host.entry.parent, host.config.parent, host.state)
                   for right in paths):
                raise Problem('数据目录与已有环境重叠，请换一个环境名。')
        route = request.get('route')
        options, data, fingerprint = group_options(allow_empty=True) if route else group_options()
        if runtime.file_stat(host.config):
            if 'choice_id' in request or 'egress_ip' in request:
                raise Problem('此环境已经保存配置，请沿用原设置。')
            _, _, _, port, expected, group = host.data()
            if group not in options.values():
                raise Problem('原出口组已不可用，请恢复部署时的订阅和代理组。')
        else:
            group = network.route_name(route, host=True) if route else options.get(request.get('choice_id'))
            if not group:
                raise Problem('订阅或选择已变化，请重新获取出口列表。')
            _, expected = runtime.proxy_settings('1', request.get('egress_ip', ''))
        if owner:
            port = owner['port']
            if 'egress' in owner and owner['egress'] != str(expected):
                raise Problem('实际出口与首次部署时不一致，请恢复原出口。')
            if port in claimed or owner['choice'] != envs.choice_digest(group):
                raise Problem('原端口已被占用或出口选择发生变化，请恢复原设置后再继续。')
        else:
            claimed.update(claimed_ports(data))
            actual = catalog.LocalFiles(home / runtime.CLASH_DIR).read(Path('clash-verge.yaml'))
            if actual:
                claimed.update(claimed_ports(catalog.document(actual)))
            first = int(envs.choice_digest(host.name)[:8], 16)
            for i in range(8000):
                port = 41000 + (first + i) % 8000
                if port not in claimed and available(port):
                    break
            else:
                raise Problem('未找到空闲端口，请检查已占用的本机监听。')
        return host, profile, app, port, expected, group, fingerprint
    except INVALID:
        raise Problem('无法确认环境归属。请检查已有配置权限、同名应用和专用目录，或换一个环境名。') from None


def current_handler():
    try:
        return links.default_handler()
    except INVALID:
        return None


def current_entry(host):
    tools = install.installed_tools(Path.home().resolve())
    path = install.release_path(host.state, host.entry, host.config, tools, host.name)[0]
    return host.entry.read_bytes() == install.entry_script(path, host.config)


def inspect(host, handler):
    row = {'name': host.name, 'kind': host.kind, 'ready': False, 'saved': False,
           'default': None if handler is None else bool(handler and handler[0] == str(host.handler)),
           'checks': {}, 'online': None, 'resume': False}
    try:
        command = host.inspect()
        if host.kind == 'managed':
            row['resume'] = bool(host.ownership())
            row['restore'] = bool(runtime.own_path(host.state / 'previous.json', False))
        if not runtime.file_stat(host.config):
            return row
        profile, account, _, port, _, group = host.data()
        row['saved'] = True
        if not command:
            if (host.kind == 'managed' and not host.entry.exists() and not host.launcher.exists()
                    and not host.app.exists() and any(host.state.glob('.removed-*'))):
                row['retired'] = True
            return row
        row['launcher'] = str(host.launcher)
        row['chrome'] = str(host.entry)
        checks = row['checks']
        checks['account'] = account.is_dir() and not account.stat().st_mode & 0o077
        if host.kind == 'managed':
            checks['app'] = host.registered()
            try:
                checks['cli'] = current_entry(host)
            except INVALID:
                checks['cli'] = False
        row['ready'] = host.kind != 'managed' or (checks['app'] and checks['account'] and checks['cli'])
        checks['webrtc'] = runtime.webrtc(profile)
        checks['listener'] = False
        flags = runtime.check_listener(Path.home().resolve(), port, '/usr/bin/ruby', group)
        checks.update(flags)
        runtime.check_socket(port, {'nc': '/usr/bin/nc'})
        checks['listener'] = True
    except INVALID:
        pass
    return row


def inventory():
    handler = current_handler()
    hosts = list(envs.discover(Path.home().resolve()))
    return [inspect(host, handler) for host in hosts]


def link_preview(host, restore):
    if host.kind != 'managed' or not host.inspect() or not host.data() or not host.registered():
        raise Problem('请先完成专用入口部署。')
    if not restore and not current_entry(host):
        raise Problem('请先更新主机入口并核对 Claude Code 2.1.332。')
    current = current_handler()
    if current is None:
        raise Problem('无法读取系统链接归属，请先检查 macOS 权限。')
    target = envs.link_target(host)
    if restore:
        receipt = host.state / 'previous.json'
        with os.fdopen(engine._open_private(receipt, os.O_RDONLY), 'rb') as handle:
            target = tuple(json.load(handle))
        if current != envs.link_target(host):
            raise Problem('默认处理器已改变，请刷新后再操作。')
        if target and not Path(target[0]).is_dir():
            raise Problem('原处理应用已不在原位置，请先恢复该应用。')
    if current == target:
        raise Problem('已是当前默认设置。')
    return current, target


def update_link(host, restore, expected):
    with install.install_lock(host.state.parents[1]):
        current, target = link_preview(host, restore)
        if (current, target) != expected:
            raise Problem('默认处理器发生变化，请重新确认。')
        if not restore:
            install.write_file(host.state / 'previous.json', json.dumps(current).encode(), 0o600)
            envs.install_handler(host, install.installed_tools(Path.home().resolve()))
            if current_handler() not in (current, target):
                raise Problem('系统处理器已变化，未继续切换。')
        try:
            if target:
                links.set_handler(target)
            else:
                links.unregister(host.handler, install.LSREGISTER)
        except INVALID:
            if current and current_handler() in ((), target):
                links.set_handler(current)
            raise Problem('系统没有确认切换，请检查系统提示并刷新链接归属。') from None
