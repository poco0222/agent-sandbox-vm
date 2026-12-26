"""Offline Clash preflight and live first-hop verification shared by VM entry points."""

from dataclasses import dataclass
from hashlib import sha256
from ipaddress import IPv4Address
import json
from pathlib import Path
import re
import tempfile

from native import environments, install, network_setup as clash, runtime
from native.runtime import node_digest

from . import ActionRequired, SetupError
from .network_catalog import catalog_sources, helper, valid_auth, wireguard_node
from .network_probe import panel, verify_connection


PROXY_OPTIONS = {
    'wireguard': {'private-key', 'public-key', 'pre-shared-key', 'ip', 'ipv6', 'reserved', 'mtu', 'persistent-keepalive'},
    'hysteria2': {'password', 'obfs', 'obfs-password', 'up', 'down'},
    'http': {'username', 'password', 'headers'},
    'socks5': {'username', 'password'},
    'ss': {'cipher', 'password', 'plugin', 'plugin-opts'},
    'ssr': {'cipher', 'password', 'obfs', 'obfs-param', 'protocol', 'protocol-param'},
    'trojan': {'password', 'network', 'ws-opts', 'grpc-opts', 'reality-opts'},
    'vmess': {'uuid', 'alterId', 'cipher', 'network', 'ws-opts', 'grpc-opts', 'h2-opts', 'http-opts',
              'global-padding', 'authenticated-length', 'packet-encoding'},
    'vless': {'uuid', 'flow', 'network', 'ws-opts', 'grpc-opts', 'h2-opts', 'http-opts',
              'reality-opts', 'packet-encoding', 'encryption'},
    'snell': {'psk', 'version', 'obfs-opts'},
    'anytls': {'password', 'idle-session-check-interval', 'idle-session-timeout', 'min-idle-session'},
}
COMMON_PROXY_OPTIONS = {'name', 'type', 'server', 'port', 'udp', 'tls', 'sni', 'servername', 'alpn',
                        'skip-cert-verify', 'fingerprint', 'client-fingerprint', 'ip-version', 'tfo'}
FORBIDDEN_PROXY_OPTIONS = {'dialer-proxy', 'interface-name', 'routing-mark', 'routing-table',
                           'tun', 'dns', 'rules', 'rule-providers', 'proxy-providers', 'proxy-groups',
                           'listeners', 'proxies', 'external-controller', 'mptcp'}


def _text(value, limit=512):
    return isinstance(value, str) and 0 < len(value) <= limit and value.isprintable() and bool(value.strip())


def _ipv4(value, label):
    if not isinstance(value, str):
        raise ActionRequired(f'{label}须填写 IPv4 地址。')
    try:
        address = IPv4Address(value)
    except ValueError:
        raise ActionRequired(f'{label}须填写 IPv4 地址。') from None
    if address.is_unspecified or address.is_loopback or address.is_multicast or address.is_link_local \
            or address.is_reserved:
        raise ActionRequired(f'{label}须填写可连接的 IPv4 地址。')
    return str(address)


def _proxy_value(value, depth=0):
    if depth > 8:
        return False
    if isinstance(value, dict):
        return all(_text(key, 128) and key.lower() not in FORBIDDEN_PROXY_OPTIONS and
                   _proxy_value(child, depth + 1) for key, child in value.items())
    if isinstance(value, list):
        return all(_proxy_value(child, depth + 1) for child in value)
    return _text(value, 8192) or value == '' or type(value) in (bool, int)


UDP_TYPES = {'wireguard', 'hysteria2'}


def validate_landing(value, *, allow_domain=False):
    if not isinstance(value, dict) or not isinstance(value.get('type'), str) or value['type'] not in PROXY_OPTIONS:
        raise ActionRequired('落地配置须是单个支持的 Mihomo 代理对象。')
    if value.keys() - (COMMON_PROXY_OPTIONS | PROXY_OPTIONS[value['type']]) or not _proxy_value(value):
        raise ActionRequired('落地配置包含不支持的代理字段或连接选项。')
    if not valid_auth(value, value['type']):
        raise ActionRequired('请核对落地协议的必填项、加密方式及密钥格式。')
    port = value.get('port')
    if type(port) is not int or not 1 <= port <= 65535:
        raise ActionRequired('落地端口须为 1 至 65535 的整数。')
    host = value.get('server')
    if value['type'] == 'wireguard' and not wireguard_node(value):
        raise ActionRequired('请检查 WireGuard 接口地址与密钥。')
    if (allow_domain and isinstance(host, str) and len(host) <= 253 and '.' in host
            and re.fullmatch(r'[a-zA-Z][a-zA-Z0-9-]*', host.split('.')[-1])
            and all(re.fullmatch(r'[a-zA-Z0-9](?:[a-zA-Z0-9-]{0,61}[a-zA-Z0-9])?', part) for part in host.split('.'))):
        return dict(value, server=host.lower())
    return {**value, 'server': _ipv4(host, '落地连接地址')}


def catalog(subscription_file=None) -> list[dict]:
    return [{'id': source, 'label': label, 'nodes': list(nodes)}
            for source, label, nodes, _ in catalog_sources(subscription_file)]


def selection(request):
    if not isinstance(request, dict):
        raise ActionRequired('部署配置须为一个 JSON 对象。')
    if 'first_hop' in request:
        if 'subscription' in request or 'node' in request or request.get('subscription_file') is not None:
            raise ActionRequired('首跳 VPS 和订阅节点只能选择一种。')
        try:
            proxy = validate_landing(request['first_hop'], allow_domain='source_digest' not in request)
        except ActionRequired as error:
            raise ActionRequired(str(error).replace('落地', '首跳')) from None
        proxy.pop('name', None)
        match = ('vps', proxy, ())
    else:
        sources = catalog_sources(request.get('subscription_file'))
        selection, node = request.get('subscription'), request.get('node')
        match = next(((source, nodes[node], snapshots) for source, _, nodes, snapshots in sources
                      if selection == source and isinstance(node, str) and node in nodes), None)
        if match is None:
            raise ActionRequired('请选择当前订阅中可用的具体首跳节点，然后重新预览。')
    if 'source_digest' in request and request['source_digest'] != node_digest(match[1]):
        raise ActionRequired('首跳配置在出口检测后发生变化，请重新检测。')
    return match


def check_endpoints(first, landing):
    if first['server'] == landing['server'] and first['port'] == landing['port']:
        raise ActionRequired('首跳与落地 VPS 的地址和端口相同，请选择不同的节点。')


def route_name(request, *, host):
    key = runtime.route_digest(request['source_digest'], request['landing'])
    return f"asvm-{'host' if host else 'udp'}-{request['env']}-{key}"


def dedicated_route(request, first, host_port=None):
    host = host_port is not None
    group = route_name(request, host=host)
    port = host_port if host else 49000 + int(group[-8:], 16) % 7000
    outbound = dict(request['landing'], name=group + '-exit', **{'dialer-proxy': first, 'ip-version': 'ipv4'})
    return dedicated_entries(group, port, outbound)


def dedicated_entries(group, port, outbound):
    return {'proxies': outbound,
            'proxy-groups': {'type': 'select', 'name': group, 'proxies': [outbound['name']]},
            'listeners': {'type': 'mixed', 'listen': '127.0.0.1', 'name': group + '-in', 'port': port, 'proxy': group}}


def route_input(request, host_port):
    source, proxy, source_snapshots = selection(request)
    landing = validate_landing(request.get('landing'))
    if source == 'vps':
        if not request.get('source_digest'):
            raise ActionRequired('请先检测首跳 VPS 和落地出口。')
        check_endpoints(proxy, landing)
    environment = request.get('env')
    if not isinstance(environment, str) or re.fullmatch(r'[a-z][a-z0-9]*(?:-[a-z0-9]+)*', environment) is None or len(environment) > 40:
        raise ActionRequired('请填写有效的实例名。')
    # A changed provider endpoint or credential has a different runtime identity.
    options = json.dumps([source, proxy], ensure_ascii=False, sort_keys=True).encode()
    alias = f'asvm-vm-{environment}-{sha256(options).hexdigest()[:20]}'
    payload = {'active': source if source.startswith('clash-') else None,
               'ip': landing['server'], 'alias': alias, 'node': proxy}
    host = host_port is not None
    if host or landing['type'] in UDP_TYPES:
        if not request.get('source_digest'):
            raise ActionRequired('请通过自动出口检测部署此协议。')
        if host:
            if not payload['active'] and source != 'vps':
                raise ActionRequired('主机部署须使用当前 Clash 订阅。')
            payload.update(alias=alias.replace('asvm-vm-', 'asvm-host-', 1), protect=runtime.required_rules())
        payload['route'] = dedicated_route(request, payload['alias'], host_port)
    if not host:
        payload['guard'] = runtime.required_rules()
    return payload, landing, source_snapshots


@dataclass(frozen=True)
class _NetworkPlan(clash.NetworkPlan):
    binding_digest: str = ''

    @property
    def preview_digest(self):
        digest = super().preview_digest
        if not self.binding_digest:
            return digest
        return sha256((digest + self.binding_digest).encode()).hexdigest()


def _owns_listener(request, port, sources):
    from . import guest

    if request.get('create'):
        return False
    ctx = guest._paths(request['env'])
    marker = ctx['marker']
    config = ctx['state_dir'] / 'env.sh'
    claims = {path: data for value, path, data in sources if value == port}
    if marker not in claims or claims.keys() - {marker, config}:
        return False
    guest.assets.private_dir(ctx['profile_dir'], create=False)
    owner = claims[marker]
    if type(owner.get('version')) is not int or owner['version'] != 1 or owner.get('host_port') != port:
        return False
    if config not in claims:
        # An interrupted install can have a recorded source but no controller yet.
        return (not config.is_symlink() and not config.exists()
                and owner.get('yaml_sha256') == sha256(guest._read_file(ctx['source'])).hexdigest())
    guest.assets.private_dir(ctx['state_dir'], create=False)
    values = claims[config]
    return (isinstance(owner.get('profiles'), list)
            and values.get('ENV_NAME') == values.get('LIMA_INSTANCE') == ctx['name']
            and values.get('STATE_DIR') == str(ctx['state_dir'])
            and values.get('LIMA_HOME') == str(ctx['lima_home'])
            and values.get('LIMA_BIN') == str(ctx['wrapper'])
            and sha256(guest._read_file(config)).hexdigest() in owner['profiles'])


def _check_vm_port(request, port, *, new_listener):
    from . import guest
    from .hosts import host_ports

    if port in host_ports(Path.home().resolve()):
        raise ActionRequired('首跳端口已绑定主机环境，请重新预览。')
    try:
        sources = []
        forwarded, listeners = guest.vm_ports(listener_sources=sources) if new_listener else guest.vm_ports()
        if port in forwarded:
            raise ActionRequired('首跳端口与已有 VM 转发冲突，请重新预览。')
        if new_listener and port in listeners and not _owns_listener(request, port, sources):
            raise ActionRequired('专用监听端口已被占用或无法确认归属，请重新预览。')
    except ActionRequired:
        raise
    except (OSError, KeyError, TypeError, ValueError):
        raise ActionRequired('无法核对已有 VM 的端口，请检查实例配置后重试。') from None


def _plan(request, *, host_port=None):
    from . import instances

    payload, landing, source_snapshots = route_input(request, host_port)
    proxy = payload['node']
    home = Path.home().resolve()
    try:
        root = clash.clash_root(home / clash.CLASH_DIR)
        # Include stopped and duplicate controllers, even if unavailable in the UI.
        bindings = tuple(sorted((v['LANDING_IP'], v['FIRST_HOP_SHA256'],
                                 v.get('ENV_NAME', ''), v.get('HOST_PROXY_PORT', ''))
                                for v in instances.control_profiles()
                                if not v.get('ASVM_CLIENT') and v.get('LANDING_IP') and v.get('FIRST_HOP_SHA256')))
        payload['bindings'] = [row[:2] for row in bindings]
    except ValueError:
        raise ActionRequired('无法核对同机 VM 的首跳绑定，请检查实例配置后重试。') from None
    except (OSError, clash.SetupError):
        raise ActionRequired('请在 Clash Verge 选中本地配置或订阅，启用普通 mixed 或 HTTP 监听。') from None
    try:
        # A host can still depend on its group while its listener is missing.
        hosts = []
        for host in environments.discover(home):
            if runtime.file_stat(host.config):
                _, _, _, port, _, group = host.data()
                hosts.append((host.name, port, group))
        hosts.sort()
        payload['host_groups'] = [group for _, _, group in hosts]
    except (OSError, KeyError, ValueError, runtime.SetupError):
        raise ActionRequired('无法核对主机环境的代理组，请检查主机配置后重试。') from None
    binding_digest = sha256(json.dumps([bindings, hosts]).encode()).hexdigest() if bindings or hosts else ''
    try:
        with tempfile.TemporaryDirectory(prefix='asvm-clash-vm-') as directory:
            stage = Path(directory).resolve()
            metadata = helper('plan', json.dumps(payload, ensure_ascii=False).encode(), root, stage, cwd=stage)
            if 'script_rules' in metadata and not runtime.protected_rules(metadata['script_rules']):
                raise ActionRequired('覆写后无法保证防直连规则生效，请手动接入。')
            snapshots = dict(metadata['snapshots'])
            for path, checksum in source_snapshots:
                if snapshots.setdefault(path, checksum) != checksum:
                    raise ActionRequired('订阅或缓存在预览期间发生变化，请重新检测。')
            changes = tuple((file, (stage / 'output' / file).read_bytes()) for file in metadata['files'])
            if metadata.get('new_listener'):
                clash.check_port(metadata['port'])
            if changes:
                clash.offline_validate(root, stage, metadata['providers'], clash.installed_mihomo(home))
            clash.check_snapshots(root, snapshots.items())
    except clash.SetupError:
        raise ActionRequired('未能离线校验 Clash 首跳候选，请检查附带的 Mihomo、订阅缓存和配置是否发生变化。') from None
    except OSError:
        raise ActionRequired('无法安全读取 Clash 候选，请检查配置目录和文件权限。') from None

    chain = metadata['chain']
    port = metadata['port']
    if host_port is None and metadata.get('new_listener'):
        _check_vm_port(request, port, new_listener=True)
    if not changes:
        summary = 'Clash 磁盘配置已包含固定首跳规则，部署时将实测当前生效的连接。'
    else:
        summary = '已离线校验。将备份当前订阅的扩展，增补专用节点和规则。请确认维护窗口。'
        if metadata['new_listener_list']:
            summary += '将新建本订阅的监听列表，今后上游新增监听需手动合并。'
        if len(changes) > 1 or any(file == 'profiles.yaml' for file, _ in changes):
            summary += '请在写入前完全退出 Clash Verge，写入后再打开。'
        else:
            summary += '写入后请在 Clash Verge 重新加载当前配置。'
    private_paths = tuple(file for file, _ in changes if file != 'profiles.yaml')
    group = payload['route']['proxy-groups']['name'] if 'route' in payload else chain[0]
    if changes and 'route' in payload:
        summary = '将在当前配置的扩展中保存双跳节点和专用本机监听。' + summary
    plan = _NetworkPlan(root, port, group, tuple(sorted(snapshots.items())), changes, summary,
                        reuse_port=not metadata.get('new_listener'), private_paths=private_paths,
                        new_listener_list=metadata['new_listener_list'], cloned=metadata['cloned'],
                        binding_digest=binding_digest)
    return plan, chain, dict(proxy, name=chain[-1]), landing


def client_route(request, *, measure=False):
    key = request['client']
    if (not isinstance(key, str) or key not in panel.CLIENTS or request.get('subscription_file') is not None
            or {'first_hop', 'subscription'} & request.keys()):
        raise ActionRequired('请仅选择一个运行中的客户端和具体节点。')
    landing = validate_landing(request.get('landing'), allow_domain=True)
    if landing['type'] in UDP_TYPES:
        raise ActionRequired('此客户端暂不支持 WireGuard 或 Hysteria2 落地，请选择 TCP 落地。')
    try:
        ip = IPv4Address(landing['server'])
        if not ip.is_global or ip.is_multicast or ip.is_reserved:
            raise ValueError
    except ValueError:
        raise ActionRequired('此客户端仅支持落地公网 IPv4，暂不支持域名。') from None
    try:
        route = panel.Client(key).route(str(ip), landing['port'], request['node'])
        if not measure and request.get('source_digest') != route.binding:
            raise ActionRequired('首跳或落地绑定已变化，请重新检测。')
        return route
    except panel.MissingRule:
        if measure:
            raise
        raise ActionRequired('首跳规则已变化，请重新检测。') from None
    except panel.ClientError as error:
        raise ActionRequired(str(error)) from None
    except ActionRequired:
        raise
    except panel.CLIENT_ERRORS:
        raise ActionRequired('无法核验本机客户端，请检查授权并刷新节点。') from None


def preview(request) -> dict:
    if 'client' in request:
        route = client_route(request)
        return {'port': route.listener, 'changed': False, 'requires_maintenance': False,
                'requires_relaunch': False, 'summary': panel.CLIENTS[route.key][0] + ' 已固定首跳，部署时将复查连接。',
                'fingerprint': route.binding, 'first_hop_sha256': route.binding}
    plan, chain, _, _ = _plan(request)
    return {'port': plan.port, 'changed': plan.changed, 'requires_maintenance': plan.changed,
            'requires_relaunch': plan.requires_relaunch, 'summary': plan.summary, 'fingerprint': plan.preview_digest,
            'first_hop_sha256': sha256(chain[-1].encode('utf-8')).hexdigest()}


def ensure_first_hop(request, *, expected_fingerprint=None, expected_first_hop_sha256=None) -> int:
    if 'client' in request:
        route = client_route(request)
        if (expected_first_hop_sha256 != route.binding
                or expected_fingerprint is not None and expected_fingerprint != route.binding):
            raise ActionRequired('首跳绑定已更改，请重新预览。')
        try:
            with route.connect():
                return route.listener
        except panel.CLIENT_ERRORS:
            raise ActionRequired('未核实本次连接经过所选首跳，请检查客户端和落地服务。') from None
    plan, chain, proxy, landing = _plan(request)
    if expected_fingerprint is not None and plan.preview_digest != expected_fingerprint:
        raise ActionRequired('Clash 配置自确认后发生变化，请重新预览并确认维护影响。')
    if expected_first_hop_sha256 is not None and sha256(chain[-1].encode('utf-8')).hexdigest() != expected_first_hop_sha256:
        raise ActionRequired('Clash 首跳节点自确认后发生变化，请重新预览并选择节点。')
    if plan.changed and request.get('maintenance') is not True:
        raise ActionRequired(plan.summary)
    if plan.changed:
        try:
            home = Path.home().resolve()
            state = install.private_dir(home / 'DevTools/state/claude-env-kit', home)
            with install.install_lock(state):
                from . import guest
                # A different environment may have been published while we waited.
                if _plan(request) != (plan, chain, proxy, landing):
                    raise ActionRequired('首跳绑定或 Clash 配置已变化，请重新预览。')
                if plan.reuse_port:
                    _check_vm_port(request, plan.port, new_listener=False)
                if request.get('create'):
                    guest.check_new(request['env'])
                clash.apply_network(plan, state / 'clash-backups', maintenance_confirmed=True)
        except (OSError, clash.SetupError) as error:
            if plan.requires_relaunch and str(error).startswith('更新扩展引用前'):
                raise ActionRequired('请在维护窗口完全退出 Clash Verge，再继续部署。') from None
            raise ActionRequired('Clash 写入未完成，请检查是否有其他修改后重新预览。已生成的备份位于本机 Clash 安装备份目录。') from None
        action = '重新打开 Clash Verge' if plan.requires_relaunch else '在 Clash Verge 重新加载当前配置'
        raise ActionRequired(f'Clash 首跳规则已备份并写入。请{action}，然后继续部署。')
    if landing['type'] in UDP_TYPES:
        verify_connection(plan.root, plan.port, landing['server'], landing['port'], chain, proxy,
                          route=dedicated_route(request, chain[-1]))
    else:
        verify_connection(plan.root, plan.port, landing['server'], landing['port'], chain, proxy)
    return plan.port
