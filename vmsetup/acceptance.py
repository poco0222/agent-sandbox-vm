"""Fresh local or explicitly authorized measurements. Never infer an authentication state."""
from hashlib import sha256
import ipaddress
import json
import os
from pathlib import Path
import re
import socket
import subprocess
import time

from native import environments, install, runtime
from . import browser_probe, checkup, egress, guest, hosts, instances, local, network_probe
from .checkup import row

DRIFT = '环境、服务或浏览器已变化。本轮结果已作废，请重新检查。'
EARLY_EOF = 1.5
CONTROL_IDLE = 2.3


def flag(value):
    return 'pass' if value is True else 'fail' if value is False else 'unknown'


# Pin only after reviewing the complete cc-to-execve path, including final environment overrides.
NY_ENTRY_SHA256 = '6589b0e1f02bcebce37e81f1f5cd0e4a666e6da9f7cb67c745f9de9ad3966013'


def ny_contract(host):
    def script(path):
        info = runtime.own_path(path, False)
        if not info or info.st_mode & 0o022 or not os.access(path, os.X_OK):
            raise ValueError
        with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), 'rb') as stream:
            if os.fstat(stream.fileno()) != info or info.st_size > 256 * 1024:
                raise OSError
            data = stream.read(info.st_size + 1)
            if len(data) != info.st_size or path.lstat() != info:
                raise OSError
            return data

    try:
        checkup.parents(host.entry)
        if script(host.launcher) != install.launcher_script(host.entry):
            return False
        if sha256(script(host.entry)).hexdigest() == NY_ENTRY_SHA256:
            return True
    except (ValueError, runtime.SetupError, checkup.Problem):
        return False
    except OSError:
        pass
    return None


def host_snapshot(host, identity=None):
    profile, account, _, port, _, group = host.data()
    if identity is None:
        try:
            identity = runtime.check_listener(Path.home().resolve(), port, '/usr/bin/ruby', group,
                                              external=host.external()).identity
        except runtime.ListenerMissing:
            identity = ()
    return (tuple(local.stamp(p) for p in (host.config, host.owner, host.launcher, host.entry,
            Path.home().resolve() / runtime.CLASH_DIR / 'clash-verge.yaml')),
            tuple((p.stat().st_dev, p.stat().st_ino, p.stat().st_mode) for p in (profile, account)), port, identity)


def local_route():
    # Numeric route lookup only. A default route says nothing about the proxy tunnel.
    try:
        result = subprocess.run(['/sbin/route','-n','get','-inet6','default'],capture_output=True,
                                env={'LC_ALL':'C'}, timeout=3)
        # macOS route can report a missing entry with exit status zero.
        if any(b'not in table' in stream.lower() for stream in (result.stderr, result.stdout)):
            return 'absent'
        if result.returncode == 0 and not result.stderr.strip():
            fields = [line.strip().partition(b':') for line in result.stdout.splitlines()]
            destinations = [value.strip() for key, _, value in fields if key == b'destination']
            interfaces = [value.strip() for key, _, value in fields if key == b'interface']
            if (len(destinations) == 1 and destinations[0] in (b'default', b'::', b'::/0')
                    and len(interfaces) == 1 and re.fullmatch(rb'[A-Za-z][A-Za-z0-9_.-]*', interfaces[0])):
                return 'found'
    except (OSError, subprocess.SubprocessError):
        pass
    return 'unknown'


def tunnel_comparison(port):
    # A proxy that closes all idle tunnels cannot provide target-specific evidence.
    try:
        for target in (b'api6.ipify.org:443', b'api6.ipify.org:443', b'api.ipify.org:443'):
            control = target == b'api.ipify.org:443'
            with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as peer:
                peer.settimeout(2)
                peer.connect(('127.0.0.1', port))
                peer.sendall(b'CONNECT ' + target + b' HTTP/1.1\r\nHost: ' + target + b'\r\n\r\n')
                deadline = time.monotonic() + 2
                header = b''
                while b'\r\n\r\n' not in header:
                    remaining = deadline - time.monotonic()
                    if remaining <= 0 or len(header) >= 8192:
                        return False
                    peer.settimeout(remaining)
                    chunk = peer.recv(8192 - len(header))
                    if not chunk:
                        return False
                    header += chunk
                lines = header.split(b'\r\n')
                if (lines[-2:] != [b'', b''] or
                        not re.fullmatch(rb'HTTP/1\.[01] 200(?: [ -~]*)?', lines[0])):
                    return False
                for line in lines[1:-2]:
                    if not re.fullmatch(rb"[!#$%&'*+.^_\x60|~0-9A-Za-z-]+:[\t -~]*", line):
                        return False
                    key, _, value = line.lower().partition(b':')
                    if (key == b'transfer-encoding' or (key == b'content-length' and value.strip() != b'0')
                            or (key in (b'connection', b'proxy-connection') and b'close' in value)):
                        return False
                peer.settimeout(CONTROL_IDLE if control else EARLY_EOF)
                start = time.monotonic()
                try:
                    data = peer.recv(1)
                except socket.timeout:
                    return control and time.monotonic() - start >= CONTROL_IDLE
                if control or data or time.monotonic() - start >= EARLY_EOF:
                    return False
    except OSError:
        return False
    return False


def web_ipv6(host, tools, checks, route, before):
    port = before[2]
    if before != host_snapshot(host):
        raise hosts.Problem(DRIFT)
    signal = runtime.ipv6_probe(port, tools, web=True)
    if signal == 'handshake_eof':
        detail = 'IPv6 隧道建立后 TLS 握手提前中断。'
        if not all(checks.get(k) is True for k in ('ipv6', 'ipv6_config', 'dns_ipv6')) or route != 'absent':
            return 'unknown', detail + '未确认代理和 DNS 均禁用 IPv6 且本机无默认 IPv6 路由，未做对照。'
        if before != host_snapshot(host) or local_route() != 'absent':
            raise hosts.Problem(DRIFT)
        if not tunnel_comparison(port):
            return 'unknown', detail + '未取得有效的空闲隧道对照，请核对专用代理后重测。'
        if before != host_snapshot(host) or local_route() != 'absent':
            raise hosts.Problem(DRIFT)
        return 'observed', (detail + '未发送 TLS 数据时，两次 IPv6 隧道也提前关闭，'
                            'IPv4 对照保持连接。本次未观察到 IPv6 出口，不能证明所有路径均已阻断。')
    state = 'observed' if signal in runtime.IPV6_SIGNALS else 'fail' if signal == 'reachable' else 'unknown'
    return state, runtime.IPV6_DETAILS[signal]


def exit_location(port):
    result = subprocess.run(['/usr/bin/curl', '-q', '--noproxy', '', '--proxy', runtime.proxy_url(port),
                             '--fail', '--silent', '--max-time', '10', '--max-filesize', '32768',
                             'https://ipinfo.io/json'], capture_output=True, timeout=12, check=True,
                            env={'PATH': '/usr/bin:/bin'})
    return egress.observation(json.loads(result.stdout))


def verify_exit(host, *, location=False):
    before = host_snapshot(host)
    result = hosts.inspect(host, hosts.current_handler())
    checks = result['checks']
    if result['ready'] and checks.get('network') is True:
        result['online'] = False
        try:
            tools = {'nc':'/usr/bin/nc','curl':'/usr/bin/curl'}
            _, _, _, port, expected, _ = host.data()
            if not before[-1] or before != host_snapshot(host):
                raise hosts.Problem(DRIFT)
            result['ipv4State'] = 'fail'
            runtime.check_proxy(port, expected, tools)
            result['ipv4State'] = 'pass'
            route = local_route()
            result['ipv6State'], result['ipv6Probe'] = web_ipv6(host, tools, checks, route, before)
            result['online'] = result['ipv6State'] == 'observed'
            if location:
                if before != host_snapshot(host):
                    raise hosts.Problem(DRIFT)
                # Only an explicitly requested, ipify-verified address may leave this check.
                result['exit'] = {'egress_ip': str(expected)}
                observed = exit_location(port)
                if observed['egress_ip'] == str(expected):
                    result['exit'] = observed
                else:
                    result['online'] = False
                    result['location_mismatch'] = True
        except hosts.INVALID:
            pass
        if before != host_snapshot(host):
            raise hosts.Problem(DRIFT)
    return result


def host_report(name, online, guide=None, sampled=None, *, observation=None):
    home = Path.home().resolve()
    host = next((h for h in environments.discover(home) if h.name == name), None)
    if not host or host.kind not in ('ny','managed'):
        raise hosts.Problem('请选择已识别的主机环境。')
    ny = host.kind == 'ny'
    before = host_snapshot(host) if online else None
    inspected = hosts.inspect(host, None, observation)
    route = local_route()
    checks = inspected['checks']
    apps_ok = all(local.deps.installed(app) for app in local.deps.APP_EXECUTABLES)
    cli_ok = ny or (checks['cli'] if 'cli' in checks else local.deps.installed(local.deps.CLI))
    items = [row('主机应用与命令', flag(apps_ok and cli_ok),
                 '检查 Chrome 和 Clash Verge，原装命令版本不受管。' if ny else
                 '检查 Chrome、Clash Verge 和官方 Claude Code 2.1.332。'),
             row('专用入口', 'found' if ny and inspected['ready'] else flag(inspected['ready']),
                 '检查原装入口结构、归属与执行权限，不执行脚本。' if ny else
                 inspected.get('installHint') or '核对入口、工具路径、发布记录与专用账号目录。')]
    browser = 'unknown'
    isolated = None
    contract = ny_contract(host) if ny and inspected.get('saved') else None
    if inspected['ready']:
        profile, account, _, port, expected, group = host.data()
        if observation is not None:
            browser, root = hosts.browser_state(profile, port)
            observation['context'] = (host_snapshot(host, observation.get('identity', ())), route,
                                      local.stamp(profile / 'Default/Preferences'), browser, root)
        else:
            browser = runtime.chrome_running('/bin/ps', profile, port)
        if ny:
            tools = {'nc':'/usr/bin/nc','curl':'/usr/bin/curl'}
            isolated = checks.get('account')
        else:
            _, _, identity = checkup.target(name)
            isolated = bool(identity)
            if items[0]['state'] == 'pass':
                if online:
                    tools = install.installed_tools(home)
                blocked = ('ANTHROPIC_API_KEY','ALL_PROXY','CLAUDE_CONFIG_DIR','NODE_OPTIONS','OPENAI_API_KEY','OPENAI_OTHER')
                kept = ('CLAUDE_CODE_ENTRYPOINT','CLAUDE_CODE_EMIT_SESSION_STATE_EVENTS')
                sample = runtime.isolated_env(port, dict.fromkeys(blocked + kept, 'fixture'))
                contract = (checks.get('cli') and checks.get('entry')
                            and not set(blocked).intersection(sample) and all(sample.get(k) == 'fixture' for k in kept)
                            and sample.get('HTTPS_PROXY') == runtime.proxy_url(port))
    restricted = checks.get('network') is True and checks.get('core_file', False) is None
    message = inspected.get('networkMessage', '')
    if not restricted:
        message = message.replace(runtime.CORE_NOTICE, '').strip()
    if observation is not None:
        observation.update(problem=hosts.network_problem(inspected, browser), checks=checks,
                           notice=message if checks.get('network') else '')
    items += [
        row('专用资料与账号目录', flag(isolated), '核对原装资料路径和账号目录权限。' if ny else '检查目录归属、权限及与其他环境的重叠。'),
        row('命令环境隔离', flag(contract),
            ({True: '启动行和完整脚本摘要与已审版本一致，静态核对变量过滤、专用目录和代理设置。未执行原装脚本。',
              False: '原装入口未就绪或启动行、文件权限不符合要求，请核对原入口。',
              None: '无法匹配已审脚本版本，请核对原入口的变量过滤与代理设置。未执行原装脚本。'}[contract] if ny else
            '核对入口版本与合成变量过滤，包括 OPENAI_*、NODE_OPTIONS 和 Claude Code 会话变量。版本不一致请先维护入口。')),
        row('主机网络启动检查', flag(checks.get('network')), message or
            '核对本地监听归属、控制器和规则。无公网探测，不能证明真实分流。'),
        row('专用监听归属', flag(checks.get('listener')), '核对回环监听、控制器对端和运行内核。'),
        row('内核文件', 'review' if restricted else flag(checks.get('core_file')),
            runtime.CORE_NOTICE if restricted else '检查内核路径、属主和权限。'),
        row('代理组当前选择', flag(checks.get('group')), '核对专用组当前选择，真实出口需联网检测。'),
        row('规则模式', flag(checks.get('mode')), '核对生效配置与控制器。'),
        row('防直连规则', flag(checks.get('reject')), '核对必要规则顺序和启用状态。no-resolve 仅由配置佐证。'),
        row('TUN 已启用', flag(checks.get('tun')), '以运行状态为准。配置明确关闭时也会暂停。'),
        row('代理禁用 IPv6', flag(checks.get('ipv6')), '以运行状态为准。配置明确开启时也会暂停。'),
        row('代理 DNS 禁用 IPv6', flag(checks.get('dns_ipv6')), '仅代表生效配置，缺少明确设置时无法确认。'),
        row('本机 IPv6 默认路由', route, '仅查询本机路由表，不代表专用代理出口是否可达。'),
        row('Chrome WebRTC 策略', flag(checks.get('webrtc')), '偏好设置仅代表配置。')]
    ipv4 = path = ipv6 = compare = ice = chrome6 = 'untested'
    v6detail = '专用代理 IPv4 和连接核实后，再检查该代理的 IPv6 出口。'
    icedetail = '点击「联网检测」后采样。'
    wireguard = False
    dns = '最终解析器未确认。代理收到域名也不能排除本地解析。'
    can_measure = bool(inspected['ready'] and isolated and (ny or contract)
                       and all(checks.get(k) is True for k in ('webrtc','network')))
    if observation is not None:
        observation['can_measure'] = can_measure
    if online:
        if not can_measure:
            raise hosts.Problem('入口、隔离或网络配置未通过。请先完成本机检查，修复后再测。')
        if not before[-1] or before != host_snapshot(host):
            raise hosts.Problem(DRIFT)
        path, matched, wireguard = network_probe.host_ipv4(home, port, group, before[-1][0], expected,
                                                          external=host.external())
        ipv4 = flag(matched) if path != 'fail' else 'untested'
        if wireguard:
            dns += ' 当前 WireGuard 落地未确认远端 DNS，请核对生效配置。此提示不代表泄漏。'
        if path != 'pass' or ipv4 != 'pass':
            icedetail = '专用代理连接或固定 IPv4 未核实，已暂停后续采样。请重载代理配置后重测。'
        else:
            ipv6, v6detail = web_ipv6(host, tools, checks, route, before)
            if ipv6 != 'observed':
                icedetail = 'IPv6 检查未满足采样条件，已暂停浏览器采样。核对网络后请重新检测。'
            elif browser == 'different' or (ny and browser != 'matching') or (
                    browser == 'matching' and not browser_probe.root(profile, port)):
                icedetail = ('请先用可信原入口打开 NY 专用 Chrome，再重新检测。网页不会启动原装程序。'
                             if ny else '请核对专用 Chrome 的启动参数后重新检测。')
            else:
                if before != host_snapshot(host):
                    raise hosts.Problem(DRIFT)
                compare = ice = chrome6 = 'unknown'
                icedetail = '未收到专用 Chrome 的有效回调，请核对本机权限并保持采样页打开后重测。'
                try:
                    sample = browser_probe.measure(host, profile, port, guide if ny else None)
                except hosts.INVALID:
                    sample = None
                if sample:
                    address, state, signal, identity = sample
                    if not identity or identity != browser_probe.root(profile, port):
                        raise hosts.Problem(DRIFT)
                    if sampled is not None:
                        sampled.append(identity)
                    compare = flag(address == expected) if address else 'unknown'
                    ice, icedetail = browser_probe.ice_result(state)
                    chrome6 = 'fail' if signal == 'reachable' else 'unknown'
        browser = runtime.chrome_running('/bin/ps', profile, port)
        if sampled and browser != 'matching':
            raise hosts.Problem(DRIFT)
        if before != host_snapshot(host) or route != local_route() or not host.inspect() or not runtime.webrtc(profile):
            raise hosts.Problem(DRIFT)
    items += [
        row('Chrome 实际启动参数', {'matching':'pass','different':'fail','stopped':'untested'}.get(browser,'unknown'),
            '核对运行进程的专用资料、代理、旁路和 WebRTC 参数。'),
        row('Claude Code 进程联网', 'untested', '未启动或采集 Claude Code 业务连接。下列代理探针不能代表每次请求。'),
        row('最终 DNS 解析路径', 'review' if wireguard else 'manual', dns),
        row('Chrome IPv6 实测', chrome6, 'Chrome 收到有效 IPv6 地址，出口可达。请暂停使用并核对网络。' if chrome6 == 'fail'
            else '跨域限制、超时或无有效地址均无法证明 IPv6 已阻断。' if chrome6 == 'unknown' else '仅联网验收满足前置条件时采样。'),
        row('专用代理固定 IPv4', ipv4, '探针在同一条 TLS 连接上校验证书并比对固定出口。地址不符请暂停使用，证据不足请重测。'),
        row('域名与专用连接', path, '核对本次域名隧道的本地连接、专用监听与所选链。缺少或无法唯一关联的记录不算通过。'),
        row('专用代理 IPv6 实测', ipv6, v6detail),
        row('Chrome 固定 IPv4', compare, '仅核对专用 Chrome 的出口。地址相同也不能证明与代理探针路径一致。'),
        row('Chrome WebRTC 实测', ice, icedetail)]
    return items


def vm_observation(checks):
    watched = (*guest.REQUIRED_STATUS, 'claude_binary', 'clash_connections')
    return (checks.get('browser'), checks.get('guest_tz'), checks.get('clash_rules', {}).get('fingerprint'),
            tuple(checks.get(k,{}).get('pid') for k in ('vm_agent','tunnel_agent')),
            tuple(checks.get(k,{}).get('value') for k in ('host_proxy','tunnel_listener')),
            tuple(guest.status_state(checks, k) for k in watched),
            checks.get('clash_connections', {}).get('fingerprint'))


def changed(previous, current):
    # Idle and matching activity are both safe. Counts change during probes.
    return previous[:-1] != current[:-1] or (previous[-1] and current[-1] and previous[-1] != current[-1])


def vm_report(name, target, controller, online, prior=None):
    if target.vm_state() != 'Running':
        raise hosts.Problem('VM 未运行或状态未知。请在实例列表核对，本次不会启动 VM。')
    def snapshot():
        code, data = controller.dispatch('/api/status', authorized=True)
        if (code != 200 or data.get('stale') or data.get('external_lock')
                or (data.get('operation') or {}).get('state') == 'running'
                or not isinstance(data.get('checks'), dict)
                or not all(isinstance(v, dict) for v in data['checks'].values())
                or data.get('environment') != name or instances.discover()[0].get(name) != target):
            raise hosts.Problem(DRIFT)
        checks = data['checks']
        return (data['panel']['generation'], local.stamp(target.directory / 'env.sh'),
                *vm_observation(checks)), checks

    before, checks = snapshot()
    if prior is not None and changed(prior, before):
        raise hosts.Problem(DRIFT)
    def state(*keys):
        values = [guest.status_state(checks,k) for k in keys]
        return 'pass' if all(v == 'pass' for v in values) else 'fail' if 'fail' in values else 'unknown'

    def group(title, detail, *keys):
        failures = [f"{label}未通过" for key, label in keys if state(key) == 'fail']
        missing = [f"{label}无法确认" for key, label in keys if state(key) == 'unknown']
        return row(title, state(*(key for key, _ in keys)), '。'.join(failures + missing + [detail]))

    command = ice = 'untested'
    icedetail = '点击「联网检测」且出口检查通过后，才使用 Firefox 采样。'
    if online:
        if not controller.can_probe({'checks': checks}):
            raise hosts.Problem('已暂停联网。请在实例详情核对 VM 启动服务、网络服务、防火墙、DNS、IPv6、时区、宿主代理、隧道及首跳规则与活动连接。')
        def probe(path):
            if target.vm_state() != 'Running' or instances.discover()[0].get(name) != target:
                raise hosts.Problem(DRIFT)
            code, data = controller.dispatch(path, authorized=True)
            if code != 200 or data.get('stale') or data.get('generation') != before[0]:
                raise hosts.Problem(DRIFT)
            return data
        sample = probe('/api/egress')
        command = sample['status'] if sample.get('status') in ('pass','fail') else 'unknown'
        if command == 'pass':
            actual = sample.get('actual')
            try:
                if (not isinstance(actual, dict) or actual != sample.get('expected')
                        or not isinstance(actual.get('ip'), str) or not isinstance(actual.get('timezone'), str)
                        or not actual['timezone'].strip()):
                    raise ValueError
                ipaddress.ip_address(actual['ip'])
            except ValueError:
                command = 'unknown'
        if command == 'pass':
            if changed(before, snapshot()[0]):
                raise hosts.Problem(DRIFT)
            audit = probe('/api/firefox-audit-stun')
            rtc = audit.get('webrtc')
            ice, icedetail = 'unknown', '无法确认，本次未取得有效的 Firefox 联网样本。'
            if audit.get('reason') == 'isolation_unverified':
                icedetail = '客机隔离条件无法确认，未放行 Firefox 公网探测。'
            if (audit.get('status') == 'ok' and audit.get('mode') == 'stun' and isinstance(rtc, dict)
                    and rtc.get('state') in ('pass', 'observed', 'unknown', 'fail')):
                ice = rtc['state']
                icedetail = rtc['title'] + '。' + rtc['detail']
        after, _ = snapshot()
        if changed(before, after) or target.vm_state() != 'Running':
            raise hosts.Problem(DRIFT)
    browser = checks.get('browser', {})
    idle = guest.idle_connections(checks.get('clash_connections', {}))
    session = browser.get('value') if browser.get('status') == 'info' else None
    if session not in ('active','inactive'):
        session = 'unknown'
    browser_command = (f"~/DevTools/state/{name}-vm/ctl.sh browser" if target.directory.name == name + "-vm"
                       else "该实例控制目录中的 ./ctl.sh browser")
    return [group('运行与服务依赖', '复用该实例的服务检查。', ('vm','VM 运行状态'),
                  ('mihomo.service','Mihomo 服务')),
            group('项目挂载与环境变量', '只读挂载边界和客机环境检查。', ('mount_boundary','项目挂载'),
                  ('claude_env_hygiene','客机环境变量')),
            group('防火墙和隧道', '防火墙规则检查未模拟断网故障。', ('firewall','防火墙'), ('tunnel_listener','隧道监听')),
            row('宿主 TUN', 'na', 'VM 使用客机隔离和反向隧道，无需清理主机。'),
            group('客机 DNS 与 IPv6', '来自实例当前隔离诊断。', ('dns_isolation','DNS 隔离'), ('ipv6_isolation','IPv6 隔离')),
            row('Firefox 会话', session, f'临时采样不会保持会话。如需打开常驻会话，在本机终端运行 {browser_command}。'),
            row('Firefox 资料与参数', 'manual', '在客机专用 Firefox 打开 about:support，核对配置目录和启动参数。'),
            group('宿主代理与隧道服务', '核对宿主监听和反向隧道进程。', ('host_proxy','宿主代理'), ('tunnel_agent','隧道服务')),
            row('首跳规则', state('clash_rules'), '核对生效规则和预期首跳是否一致。'),
            row('首跳活动连接', 'untested' if idle else state('clash_connections'),
                '未观测到活动连接，可继续联网采样。' if idle else '核对当前活动连接是否经过预期首跳。'),
            row('客机时区', state('guest_tz'), '核对客机系统、用户和 Firefox 启动脚本的时区。'),
            row('VM 启动服务', state('vm_agent'), '核对宿主 VM 启动服务。'),
            row('nftables 服务', state('nftables.service'), '核对客机防火墙服务。'),
            row('systemd-networkd 服务', state('systemd-networkd.service'), '核对客机网络服务。'),
            row('客机语言环境', state('guest_locale'), '核对客机系统与用户语言设置。'),
            row('systemd 服务加固', state('systemd_hardening'), '核对防火墙持久化和网络服务启动顺序。'),
            row('联网、固定出口与时区', command, '仅采信本次客机出口实测。'),
            row('Firefox WebRTC 实测', ice, icedetail),
            row('Firefox 与命令端出口一致', 'manual', '使用该 VM 的 Firefox 访问 ipinfo.io/json，与实例出口明细对照。宿主浏览器不作证据。')], before


def context(kind, name):
    if kind == 'vm':
        target = instances.discover()[0].get(name)
        if not target:
            raise hosts.Problem(DRIFT)
        return (target, target.vm_state(), *(local.stamp(target.directory / key) for key in
                ('env.sh','ctl.sh','.vm-lifecycle.lock','open-claude-browser.sh','guest-firefox-audit.py')))
    host = next((h for h in environments.discover(Path.home().resolve()) if h.name == name), None)
    if not host:
        raise hosts.Problem(DRIFT)
    try:
        profile, _, _, port, *_ = host.data()
        browser, identity = hosts.browser_state(profile, port)
        return (host_snapshot(host), local_route(), local.stamp(profile / 'Default/Preferences'), browser, identity)
    except hosts.INVALID:
        return None
