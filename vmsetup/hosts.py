"""Host environment inventory. Keep raw network documents and expected addresses off the wire."""
from collections import Counter
from hashlib import sha256
from ipaddress import IPv4Address
import json
import os
from pathlib import Path
import plistlib
import re
import socket
import subprocess
from xml.parsers.expat import ExpatError

from native import environments as envs, install, links, network_setup as clash, runtime
from . import browser_probe, engine, guest, network, network_catalog as catalog


class Problem(Exception):
    """Static, public guidance only."""


SOURCE_FIX = '先在 Clash Verge 导入订阅，选为当前配置，更新节点缓存并重载。请核对扩展引用与文件权限。'
INVALID = (OSError, ValueError, TypeError, IndexError, KeyError, AttributeError, RuntimeError, runtime.SetupError,
           subprocess.SubprocessError)


def reserved():
    return guest.reserved_ports()


def group_options(*, new_listener=False):
    home = Path.home().resolve()
    try:
        root = clash.clash_root(home / runtime.CLASH_DIR)
        info = catalog.helper('host-options', b'', root)
        if info['custom']:
            raise Problem('当前订阅使用自定义脚本。请用双跳部署预留端口，手动配置后重新检测。')
        if new_listener and info['inherited']:
            raise Problem('当前监听来自订阅、全局配置或共享扩展。请改用双跳部署预留端口，按指引手动接入。')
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
    if not options:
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
        if row.get('type') == 'tun' and 'port' not in row:
            continue
        for block in str(row['port']).split(','):
            if not re.fullmatch(r'\s*[0-9]+\s*(?:-\s*[0-9]+\s*)?', block):
                raise ValueError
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


def reservations_for(home, host=None):
    claimed = set()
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
    claimed.update(port for port, _ in reservations)
    return claimed, reservations


def host_ports(home):
    try:
        return reservations_for(home)[0]
    except INVALID:
        raise network.ActionRequired('无法核对本机专用端口归属，请检查主机环境记录。') from None


def effective(home):
    raw = catalog.LocalFiles(home / runtime.CLASH_DIR).read(Path('clash-verge.yaml'))
    if not raw:
        raise Problem('请打开 Clash Verge 并重载当前配置。')
    return catalog.document(raw), sha256(raw).digest()


def external_options(data, claimed):
    listeners = data.get('listeners') or []
    names = Counter(row.get('name') for row in listeners)
    groups = data.get('proxy-groups') or []
    nodes = data.get('proxies') or []
    counts = Counter(row.get('name') for row in groups + nodes)
    selectors = {row.get('name'): row for row in groups}
    targets = {row.get('name'): row for row in nodes}
    blocked = claimed | claimed_ports(dict(data, listeners=[]))
    ports = Counter()
    for row in listeners:
        ports.update(claimed_ports({'listeners': [row]}))
    options = {}
    for row in listeners:
        try:
            port = int(row['port'])
            group = row['proxy']
            if (str(port) != str(row['port']) or not 1024 <= port <= 65535 or port in blocked
                    or ports[port] != 1 or names[row.get('name')] != 1
                    or not isinstance(group, str) or not group.strip() or len(group) > 512
                    or group.startswith('asvm-') or group.upper() in catalog.RESERVED
                    or re.search(r'[\x00-\x1f\x7f-\x9f]', group) or counts[group] != 1):
                continue
            selector = selectors[group]
            target, = selector['proxies']
            if counts[target] != 1 or target.upper() in catalog.RESERVED or targets[target]['type'] not in catalog.REQUIRED_FIELDS:
                continue
            key = runtime.external_identity(row, selector, targets[target])
            options[key] = (port, group)
        except INVALID:
            continue
    return options


def route_options(root):
    return catalog.helper('host-route', json.dumps(runtime.required_rules()).encode(), root)


def access(home):
    notice = ''
    try:
        info = route_options(clash.clash_root(home / runtime.CLASH_DIR))
        if info['custom'] and not (info['compatible'] and info['aligned']):
            notice = '当前订阅使用自定义脚本'
        elif info['inherited']:
            notice = '已有监听来自订阅、全局配置或共享扩展'
    except INVALID:
        notice = '无法读取当前订阅扩展'
    try:
        data, _ = effective(home)
    except INVALID + (Problem,):
        return notice, {}, runtime.required_rules(), False
    rules = data.get('rules') or []
    protected = runtime.protected_rules(rules)
    missing = []
    if not protected:
        present = {','.join(part.strip() for part in r.split(',')).replace(',REJECT-DROP', ',REJECT')
                   for r in rules if isinstance(r, str)}
        missing = [r for r in runtime.required_rules() if r not in present]
    options = external_options(data, reserved() | host_ports(home))
    return notice, options, missing, not protected and not missing


def recover(home, host, owner):
    data, fingerprint = effective(home)
    matches = [r['proxy'] for r in data.get('listeners') or [] if str(r.get('port')) == str(owner['port'])
               and isinstance(r.get('proxy'), str) and envs.choice_digest(r['proxy']) == owner['choice']]
    if len(matches) != 1 or not re.fullmatch('asvm-host-' + host.name + '-[0-9a-f]{20}', matches[0]):
        raise Problem('未找到原专用双跳。请重载原配置后再试，或用原参数继续。本工具不会改写现有连接。')
    if owner.get('manual') and network.dedicated_entries(
            matches[0], owner['port'], {'name': matches[0] + '-exit'})['listeners'] not in data['listeners']:
        raise Problem('手动配置的监听与原预留不符，请按原参数修正后再试。')
    return matches[0], fingerprint


def select(request, *, untouched=None):
    home = Path.home().resolve()
    host = envs.managed(home, request['name'])
    try:
        host.inspect()
        owner = host.ownership()
        if bool(owner) != request['resume']:
            raise Problem('该环境已存在，请从列表继续部署。' if owner else '未找到原部署记录，请刷新环境列表。')
        profile, account, app = runtime.isolated_paths(home, host.name)
        claimed, reservations = reservations_for(home, host)
        claimed.update(reserved())
        for _, paths in reservations:
            if any(runtime.contains(left, right) or runtime.contains(right, left)
                   for left in (profile, account, app, host.entry.parent, host.config.parent, host.state)
                   for right in paths):
                raise Problem('数据目录与已有环境重叠，请换一个环境名。')
        route = request.get('route')
        saved = runtime.file_stat(host.config)
        manual = ''
        external = (owner or {}).get('external') or request.get('external')
        if external:
            data, fingerprint = effective(home)
            option = external_options(data, claimed).get(external)
            if not option or route or 'choice_id' in request:
                raise Problem('原有专用监听、落地或端口归属已变化，请恢复后重试。不会改写 Clash。')
            port, group = option
            expected = IPv4Address(owner['egress']) if owner else request.get('expected')
            if owner and (owner['port'] != port or owner['choice'] != envs.choice_digest(group)):
                raise Problem('已有连接与原绑定不一致，请恢复后再试。')
            return host, profile, app, port, expected, group, fingerprint, '已有连接只读接入', external
        if owner and not route and not saved and 'egress' in owner:
            if 'choice_id' in request or owner['port'] in claimed:
                raise Problem('原端口被占用或选择已变化，请核对原设置。')
            group, fingerprint = recover(home, host, owner)
            return (host, profile, app, owner['port'], IPv4Address(owner['egress']), group, fingerprint,
                    '只读找回原连接', None)
        if route or saved:
            root = clash.clash_root(home / runtime.CLASH_DIR)
            info = route_options(root)
            data = info['candidate']
            fingerprint = sha256(repr(info['snapshots']).encode()).digest()
            # After writing the extensions, the generated configuration lags until reload.
            pending = info['custom'] and owner and not owner.get('manual') and route and any(
                row.get('name') == network.route_name(route, host=True) for row in data.get('proxy-groups', []))
            if info['custom'] and not (route and info['compatible'] and (info['aligned'] or pending)):
                manual = '当前订阅使用自定义脚本'
            elif info['inherited']:
                manual = '当前监听由订阅、全局配置或共享扩展提供，写入会遮住上游更新'
            elif owner and owner.get('manual') and not (route and not saved and untouched and untouched(host, owner)):
                manual = '此环境已预留手动接入端口'
        else:
            options, data, fingerprint = group_options(new_listener=not owner)
        if saved:
            if 'choice_id' in request or 'egress_ip' in request:
                raise Problem('此环境已经保存配置，请沿用原设置。')
            _, _, _, port, expected, group = host.data()
            if not manual and not any(row.get('name') == group for row in data.get('proxy-groups', [])):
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
        return host, profile, app, port, expected, group, fingerprint, manual, None
    except install.AppMismatch as error:
        raise Problem(str(error)) from None
    except INVALID:
        raise Problem('无法确认环境归属。请检查已有配置权限、同名应用和专用目录，或换一个环境名。') from None


def current_handler():
    try:
        return links.default_handler()
    except INVALID:
        return None


PRE_OBSERVATION_RUNTIME = '5512ff6e7fcb178fad4425859f9d6890ea11d280bf71421dc8f8393510bc8dd7'
PRE_ACCESS_RUNTIME = '659f75516662dea1a2f721f6b16a973cbe6913c4b30b560c4d6bb1bf16263503'


def entry_version(host, tools):
    path, settings, _, links = install.release_path(host.state, host.entry, host.config, tools, host.name, host.external())
    if host.entry.read_bytes() == install.entry_script(path, host.config):
        return '当前版本'
    # Earlier entries do not support external bindings.
    saved, script, helpers = host.verify_release()
    if (not host.external() and settings == saved and helpers == links
            and sha256(script).hexdigest() in (PRE_OBSERVATION_RUNTIME, PRE_ACCESS_RUNTIME)):
        return '兼容旧版'
    return ''


def current_entry(host):
    return bool(entry_version(host, install.installed_tools(Path.home().resolve())))


def installation(host, command):
    deps = install.deps
    try:
        tools = install.installed_tools(Path.home().resolve())
    except INVALID:
        tools = None
    cli = tools['claude'] if tools else deps.resolve_cli()
    missing = [] if tools else [app for app in deps.APP_EXECUTABLES if not deps.installed(app)]
    if not cli:
        missing.append(f'官方 Claude Code {deps.CLI_VERSION}')
    version = entry_version(host, tools) if command and tools else ''
    conflict = '' if cli else deps.cli_conflict()
    if conflict:
        hint = conflict
    elif missing:
        hint = '缺少或未通过校验的依赖为' + '、'.join(missing) + '。请继续部署，逐项确认安装。'
    elif not tools:
        hint = '无法确认本机运行工具，请核对工具路径后刷新。'
    elif not version:
        hint = '请在「维护」中离线更新或恢复入口及工具路径。无需重新安装 Claude Code。'
    else:
        hint = ''
    return cli, version, missing, hint


def cli_source(cli):
    deps = install.deps
    home = Path.home().resolve()
    source = '未通过校验'
    if cli:
        known = (home / deps.CLI_LOCATION, home / 'DevTools/cli/claude-code/bin/claude', home / '.local/bin/claude')
        source = '已核验，来自其他位置（路径隐藏）'
        if Path(cli) in known:
            source = '已核验，使用 ~/' + str(Path(cli).relative_to(home))
    return f'Claude Code {deps.CLI_VERSION} · {source}'


def deployment_status(name):
    from . import local
    last = local.status(name)
    current = local.status()
    if current.get('record_error') or (current.get('name') == name and current['state'] not in ('idle', 'complete')
                                       and not last.get('record_error')):
        return current
    return last


def inspect(host, handler, observation=None):
    row = {'name': host.name, 'kind': host.kind, 'ready': False, 'saved': False,
           'default': None if handler is None else bool(handler and handler[0] == str(host.handler)),
           'checks': {}, 'online': None, 'resume': False}
    if host.kind == 'managed':
        row['last'] = deployment_status(host.name)
        row['restore'] = False
        if row['default']:
            try:
                restore_plan(host, handler)
                row['restore'] = True
            except INVALID + (Problem,):
                pass
    try:
        command = host.inspect()
        if host.kind == 'managed':
            owner = host.ownership()
            row['resume'] = bool(owner)
            if owner:
                row['external'] = bool(owner.get('external'))
                if not runtime.file_stat(host.config):
                    row['port'] = owner['port']
                    row['reservation'] = bool(owner.get('reservation'))
                    row['recover'] = 'egress' in owner
        if not runtime.file_stat(host.config):
            return row
        profile, account, _, port, _, group = host.data()
        row['saved'] = True
        checks = row['checks']
        if host.kind == 'managed':
            cli, version, missing, hint = installation(host, command)
            checks.update(cli=bool(cli), entry=bool(version), app=host.registered())
            if not hint and not checks['app']:
                hint = '专用 Chrome 应用尚未登记，请在「维护」中离线修复。'
            row.update(installHint=hint, missing=missing, cliSource=cli_source(cli),
                       entryVersion=version or ('待核对' if command else '未就绪'))
        if not command:
            if (host.kind == 'managed' and not host.entry.exists() and not host.launcher.exists()
                    and not host.app.exists() and any(host.state.glob('.removed-*'))):
                row['retired'] = True
            return row
        row['launcher'] = str(host.launcher)
        row['chrome'] = str(host.entry)
        checks['account'] = account.is_dir() and not account.stat().st_mode & 0o077
        row['ready'] = host.kind != 'managed' or (checks['app'] and checks['account'] and checks['cli'] and checks['entry']
                                                  and row['last']['state'] in ('idle', 'complete'))
        checks['webrtc'] = runtime.webrtc(profile)
        checks['listener'] = False
        network = runtime.check_listener(Path.home().resolve(), port, '/usr/bin/ruby', group,
                                         observation=observation, external=host.external())
        if observation is not None:
            observation['identity'] = network.identity
        checks.update(network.checks)
        row['networkMessage'] = network.problem or runtime.network_notice(checks)
    except install.AppMismatch as error:
        row['installHint'] = str(error)
    except runtime.ListenerMissing:
        checks['network'] = False
        row['networkMessage'] = '未找到专用监听，请选回部署时的订阅并重新加载。'
    except INVALID:
        pass
    return row


def browser_state(profile, port):
    try:
        state = runtime.chrome_running('/bin/ps', profile, port)
        root = browser_probe.root(profile, port) if state == 'matching' else None
        if state != 'matching' or root:
            return state, root
    except INVALID:
        pass
    return 'unknown', None


def network_problem(row, browser):
    checks = row['checks']
    if checks.get('network') is not True:
        return row.get('networkMessage') or '无法确认专用网络，请检查配置和权限后刷新。'
    if not row['ready']:
        return '无法确认专用入口，请先核对安装和目录权限。'
    if browser == 'different' or not checks.get('webrtc'):
        return '请完全退出该专用 Chrome，再从专属入口打开并核对代理和 WebRTC 防护。'
    if browser == 'unknown':
        return '无法确认专用 Chrome 进程，请核对本机权限并完全退出重复的专用浏览器后刷新。'
    return ''


def inventory():
    handler = current_handler()
    hosts = list(envs.discover(Path.home().resolve()))
    return [inspect(host, handler) for host in hosts]


def restore_plan(host, current):
    from .local import stamp
    home = Path.home().resolve()
    if host != envs.managed(home, host.name) or current != envs.link_target(host):
        raise Problem('默认处理器已改变，请刷新后再操作。')
    install.private_dir(host.state, home)
    if not host.ownership():
        raise ValueError
    record = host.state / 'previous.json'
    with os.fdopen(engine._open_private(record, os.O_RDONLY), 'rb') as handle:
        if os.fstat(handle.fileno()).st_size > 8192:
            raise ValueError
        previous = json.load(handle)
    watched = [host.owner, record]
    if previous == []:
        # Only this branch will unregister an application from the system.
        envs.verify_handler(host)
        watched.extend((host.handler, host.state / 'handler.sha256'))
    else:
        if not isinstance(previous, list) or len(previous) != 2 or not all(isinstance(v, str) for v in previous):
            raise ValueError
        path, bundle = previous
        app = runtime.clean_path(path)
        info = app / 'Contents/Info.plist'
        if (app == host.handler or bundle == current[1] or not re.fullmatch(r'[\w.-]+', bundle)
                or app.suffix.lower() != '.app' or not info.is_file() or info.is_symlink()):
            raise ValueError
        try:
            identifier = plistlib.loads(info.read_bytes()).get('CFBundleIdentifier')
        except ExpatError:
            raise ValueError from None
        if identifier != bundle:
            raise Problem('无法核对上一个处理器，请先确认原应用及其位置。')
        watched.extend((app, info))
    return current, tuple(previous), tuple(stamp(path) for path in watched)


def link_preview(host, restore):
    if restore:
        try:
            return restore_plan(host, current_handler())
        except INVALID:
            raise Problem('无法核对原处理器记录或链接应用归属，请检查文件和权限。') from None
    if host.kind != 'managed' or not host.inspect() or not host.data() or not host.registered():
        raise Problem('请先完成专用入口部署。')
    if deployment_status(host.name)['state'] not in ('idle', 'complete'):
        raise Problem('请先完成主机环境部署。')
    hint = installation(host, True)[3]
    if hint:
        raise Problem(hint)
    current = current_handler()
    if current is None:
        raise Problem('无法读取系统链接归属，请先检查 macOS 权限。')
    target = envs.link_target(host)
    if current and current[0] == target[0]:
        raise Problem('请先核对当前系统链接归属。')
    return current, target, ()


def update_link(host, restore, expected):
    with install.install_lock(host.state.parents[1]):
        plan = link_preview(host, restore)
        current, target, _ = plan
        if plan != expected:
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
