"""Run fail-closed VM deployment from the web UI."""

from contextlib import contextmanager
from datetime import datetime, timezone
import fcntl
import json
import os
from pathlib import Path
import re
import stat
import tempfile
import time

from . import ActionRequired, DEFAULT_TIMEZONE, SetupError
from . import guest, guest_assets, network


STEPS = (
    ('catalog', '检查首跳节点'),
    ('preview', '核对部署配置和维护许可'),
    ('first_hop', '实测宿主首跳'),
    ('prepare', '准备客机首启材料'),
    ('create', '创建或复用 VM 并启动反向隧道'),
    ('network', '验证防火墙并配置客机网络'),
    ('egress', '复查首跳并验证客机出口和时区'),
    ('apps', '部署客机应用'),
    ('verify', '验收 VM 环境'),
)
FAILURES = {
    'catalog': '无法读取可用的订阅节点，请检查已有订阅及本地缓存后重新检测。',
    'preview': '离线预检失败，请检查订阅选择、落地配置与实例配置。',
    'first_hop': '首跳连接实测未通过，请检查当前 Clash 配置和所选节点。',
    'prepare': '客机首启准备失败，请检查 Lima、离线材料和实例归属。',
    'create': 'VM 或反向隧道未能启动，请检查 Lima 和实例状态。',
    'network': '客机防火墙或网络配置未通过，请检查客机网络服务。',
    'egress': '出口验证未通过，请检查首跳、反向隧道、落地出口与时区。',
    'apps': '客机应用安装失败，请检查客机安装材料和服务状态。',
    'verify': '环境验收未通过，请检查客机服务、浏览器会话和 CLI。',
}
STATE_ERROR = '无法安全读取或保存部署进度，请检查部署进度目录的归属和权限。'
INTERRUPTED = '上次部署已中断。继续部署时会重新核对当前配置和运行状态。'
STEP_STATES = {'pending', 'running', 'complete', 'failed', 'action_required'}
RUN_STATES = {'idle', 'running', 'failed', 'complete', 'action_required'}
GUEST_PORTS = {'SSH_LOCAL_PORT', 'BROWSER_VNC_PORT'}
DRIFT = '部署预览已发生变化，请重新预览并确认。'
RESERVED_NODES = {'DIRECT', 'REJECT', 'REJECT-DROP', 'PASS', 'COMPATIBLE', 'GLOBAL', 'MATCH'}
REQUEST_FIELDS = {'client', 'env', 'subscription', 'node', 'first_hop', 'landing', 'egress_ip', 'timezone', 'mounts',
                  'maintenance', 'subscription_file', 'assets', 'source_digest', 'rebind', 'create'}


def _text(value, limit=512):
    return isinstance(value, str) and 0 < len(value) <= limit and value.isprintable() and bool(value.strip())


def _env(value):
    if not isinstance(value, str) or not re.fullmatch(r'[a-z][a-z0-9]*(?:-[a-z0-9]+)*', value) \
            or len(value) > 32 or value == 'example':
        raise ActionRequired('实例名须以小写字母开头，使用小写字母、数字或连字符，最多 32 字符，且不能使用保留名称。')
    return value


def _absolute(value, label):
    if not _text(value, 4096) or not Path(value).is_absolute() or '..' in Path(value).parts:
        raise ActionRequired(f'{label}须填写完整的绝对路径。')
    return Path(value)


def _subscription_file(value):
    return str(_absolute(value, '订阅文件')) if value not in (None, '') else None


def catalog(subscription_file=None):
    """Read the subscription catalog without starting services or writing deployment files."""
    subscription_file = _subscription_file(subscription_file)
    try:
        sources = network.catalog(subscription_file=subscription_file)
        result = []
        seen = set()
        for source in sources:
            source_id, label, nodes = source['id'], source['label'], source['nodes']
            if not _text(source_id) or source_id in seen or not isinstance(nodes, list):
                raise ValueError
            seen.add(source_id)
            eligible = list(dict.fromkeys(node for node in nodes
                                          if _text(node, 1024) and node.upper() not in RESERVED_NODES))
            if eligible:
                result.append({'id': source_id, 'label': label if _text(label) else '已有订阅', 'nodes': eligible})
    except SetupError:
        raise
    except Exception:
        raise ActionRequired(FAILURES['catalog']) from None
    if not result:
        raise ActionRequired('未找到可用的首跳节点，请导入或启用已有订阅，备好本地缓存后重新检测。')
    return result


def _select(request):
    if not isinstance(request, dict):
        raise ActionRequired('部署配置须为一个 JSON 对象。')
    if 'client' in request:
        network.client_route(request)
        return
    if 'first_hop' in request:
        network.selection(request)
        return
    sources = catalog(request.get('subscription_file'))
    if not any(source['id'] == request.get('subscription') and request.get('node') in source['nodes']
               for source in sources):
        raise ActionRequired('请选择当前订阅中可用的具体首跳节点，然后重新预览。')


def _mounts(values):
    if not isinstance(values, list) or len(values) > 32:
        raise ActionRequired('只读挂载须为绝对路径列表，最多 32 个目录。')
    home = Path.home().resolve()
    mounts = []
    for value in values:
        try:
            path = _absolute(value, '只读挂载').resolve(strict=True)
            if not _text(str(path), 4096) or not path.is_dir() or path == home or path in home.parents:
                raise ValueError
        except (OSError, RuntimeError, ValueError):
            raise ActionRequired('请逐个选择已存在的项目目录作为只读挂载。') from None
        if str(path) not in mounts:
            mounts.append(str(path))
    return mounts


def _validated(request):
    if request.keys() - REQUEST_FIELDS:
        raise ActionRequired('部署配置包含未知字段。')
    config = {'timezone': DEFAULT_TIMEZONE, 'maintenance': False, **request,
              'env': _env(request.get('env')), 'landing': network.validate_landing(request.get('landing')),
              'mounts': _mounts(request.get('mounts', [])),
              'subscription_file': _subscription_file(request.get('subscription_file'))}
    try:
        guest.validate_request({**config, 'mounts': request.get('mounts', [])})
    except SetupError as error:
        raise ActionRequired(str(error)) from None
    return config


def _guest_plan(request, host_port):
    result = guest.preview(request, host_port)
    if not isinstance(result, dict) or result.keys() - {'ports', 'instance', 'requires_maintenance'}:
        raise SetupError(FAILURES['preview'])
    ports = result.get('ports')
    if (result.get('instance') not in ('new', 'existing')
            or type(result.get('requires_maintenance', False)) is not bool
            or not isinstance(ports, dict) or ports.keys() != GUEST_PORTS
            or not all(type(port) is int and 1 <= port <= 65535 for port in ports.values())
            or len(set(ports.values()) | {host_port}) != len(GUEST_PORTS) + 1):
        raise SetupError(FAILURES['preview'])
    return {**result, 'ports': ports.copy()}


class _LedgerConflict(ActionRequired):
    pass


def check_new_ledger(env):
    directory = _directory(env)
    if directory and any(entry.name != "run.lock" for entry in directory.iterdir()):
        raise _LedgerConflict("已有同名 VM 部署记录，请从原环境继续或换名新建。")


def _plan(request):
    if request.get('create'):
        check_new_ledger(request['env'])
    result = network.preview(request)
    if not isinstance(result, dict) or type(result.get('requires_maintenance')) is not bool:
        raise SetupError(FAILURES['preview'])
    host_port = result.get('host_port', result.get('port'))
    if type(host_port) is not int or not 1 <= host_port <= 65535:
        raise SetupError(FAILURES['preview'])
    first_hop_sha256 = result.get('first_hop_sha256')
    if not isinstance(first_hop_sha256, str) or not re.fullmatch(r'[a-f0-9]{64}', first_hop_sha256):
        raise SetupError(FAILURES['preview'])
    guest_plan = _guest_plan(request, host_port)
    host_maintenance = result['requires_maintenance']
    guest_maintenance = guest_plan.get('requires_maintenance', False)
    ports = guest_plan['ports']
    instance_summary = ('复用已有 VM，保留现有磁盘和数据。' if guest_plan['instance'] == 'existing'
                        else '新建 VM 和磁盘，并安装独立的宿主控制入口。')
    first = "首跳 VPS" if "first_hop" in request else "所选订阅节点"
    if 'client' in request:
        first = network.panel.CLIENTS[request['client']][0] + " 指定节点"
    summary = [f"实例 {request['env']}：VM → {first} → 落地 VPS → 公网。",
               instance_summary,
               f"落地连接端口 {request['landing']['port']}，预期出口时区 {request['timezone']}。",
               f'宿主首跳监听端口 {host_port}。',
               f"实例回环端口：SSH {ports['SSH_LOCAL_PORT']}，"
               f"浏览器转发 {ports['BROWSER_VNC_PORT']}。",
               ("沿用原有目录权限。" if 'source_digest' in request and guest_plan['instance'] == 'existing'
                else f"只读挂载：{len(request['mounts'])} 个目录。")]
    network_summary = result.get('summary')
    if _text(network_summary, 1000):
        summary.append(network_summary)
    elif host_maintenance:
        summary.append('宿主 Clash 需要维护许可，可能需要重新加载配置。')
    if guest_maintenance:
        summary.append('已有 VM 的网络配置需要维护，更新期间连接可能短暂中断。')
    plan = {'mounts': request['mounts'], 'summary': '\n'.join(summary), 'requires_maintenance': host_maintenance or guest_maintenance,
            'host_port': host_port, 'host_requires_maintenance': host_maintenance, 'guest': guest_plan,
            'first_hop_sha256': first_hop_sha256}
    if 'create' in request:
        plan['create'] = request['create']
    fingerprint = result.get('fingerprint')
    if isinstance(fingerprint, str) and re.fullmatch(r'[a-f0-9]{64}', fingerprint):
        plan['fingerprint'] = fingerprint
    return plan


def preview(request):
    _select(request)
    try:
        return _plan(_validated(request))
    except SetupError:
        raise
    except Exception:
        raise SetupError(FAILURES['preview']) from None


def _progress(env, state='idle'):
    return {'env': env, 'state': state, 'deployed': state == 'complete',
            'readiness': 'unverified', 'login': 'unverified',
            'steps': [{'id': key, 'label': label, 'state': 'pending', 'message': ''} for key, label in STEPS]}


def _readiness(record):
    readiness, login = record.get('readiness'), record.get('login')
    return {'readiness': readiness if readiness in ('ready', 'failed', 'unverified') else 'unverified',
            'login': login if login in ('ready', 'pending', 'unverified') else 'unverified'}


def deployment_evidence(record):
    """Whitelist the version and timestamp independently of runtime readiness."""
    evidence = {}
    version = record.get('deployed_version')
    if isinstance(version, str) and re.fullmatch(r'[0-9]{1,9}\.[0-9]{1,9}\.[0-9]{1,9}', version):
        evidence['deployed_version'] = version
    stamp = record.get('verified_at')
    if isinstance(stamp, str) and stamp.isascii() and len(stamp) in (20, 25):
        try:
            parsed = datetime.fromisoformat(stamp.replace('Z', '+00:00'))
            if parsed.tzinfo and parsed.isoformat() == stamp.replace('Z', '+00:00'):
                evidence['verified_at'] = stamp
        except ValueError:
            pass
    return evidence


def _directory(env, create=False):
    path = Path.home().resolve(strict=True)
    if path.stat().st_uid != os.getuid() or path.stat().st_mode & 0o022:
        raise SetupError(STATE_ERROR)
    for name, mask in (('DevTools', 0o022), ('state', 0o022), ('vm-setup', 0o077), (env, 0o077)):
        path /= name
        if create:
            path.mkdir(mode=0o700, exist_ok=True)
        try:
            info = path.lstat()
        except FileNotFoundError:
            return None
        if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & mask:
            raise SetupError(STATE_ERROR)
    return path


def _open_private(path, flags):
    fd = os.open(path, flags | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600)
    info = os.fstat(fd)
    if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_nlink != 1 or info.st_mode & 0o077:
        os.close(fd)
        raise SetupError(STATE_ERROR)
    return fd


@contextmanager
def _instance_lock(path, create=False):
    try:
        fd = _open_private(path / 'run.lock', os.O_RDWR | os.O_CREAT if create else os.O_RDONLY)
    except FileNotFoundError:
        if create:
            raise
        yield True
        return
    try:
        try:
            mode = fcntl.LOCK_EX if create else fcntl.LOCK_SH
            fcntl.flock(fd, mode | fcntl.LOCK_NB)
        except BlockingIOError:
            yield False
        else:
            yield True
    finally:
        os.close(fd)


def _read_progress(directory, env):
    try:
        fd = _open_private(directory / 'status.json', os.O_RDONLY)
    except FileNotFoundError:
        return _progress(env)
    with os.fdopen(fd, 'rb') as handle:
        raw = handle.read(32769)
        if len(raw) > 32768:
            raise SetupError(STATE_ERROR)
        stored = json.loads(raw)
    if not isinstance(stored, dict) or type(stored.get('version', 1)) is not int or stored.get('version', 1) != 1 \
            or stored.get('env') != env or stored.get('state') not in RUN_STATES \
            or not isinstance(stored.get('steps'), list) or len(stored['steps']) != len(STEPS):
        raise SetupError(STATE_ERROR)
    progress = _progress(env, stored['state'])
    if progress['deployed']:
        progress.update(_readiness(stored))
        progress.update(deployment_evidence(stored))
    for step, old in zip(progress['steps'], stored['steps']):
        if not isinstance(old, dict) or old.get('id') != step['id'] or old.get('state') not in STEP_STATES \
                or not isinstance(old.get('message'), str):
            raise SetupError(STATE_ERROR)
        step.update(state=old['state'], message=old['message'])
    states = [step['state'] for step in progress['steps']]
    first = next((i for i, state in enumerate(states) if state != 'complete'), len(states))
    remaining = states[first:]
    state = progress['state']
    if state == 'complete':
        valid = not remaining
    elif state == 'idle':
        valid = all(s == 'pending' for s in states)
    else:
        # Older interrupted runs can have a completed prefix and only pending steps left.
        allowed = ('running', 'pending') if state == 'running' else (state,)
        valid = remaining and remaining[0] in allowed and all(s == 'pending' for s in remaining[1:])
    if not valid or ('deployed' in stored and stored['deployed'] is not progress['deployed']):
        raise SetupError(STATE_ERROR)
    return progress


def _inactive_progress(progress):
    if progress['state'] == 'running':
        step = next((step for step in progress['steps'] if step['state'] == 'running'), None)
        if step is None:
            step = next((step for step in progress['steps'] if step['state'] == 'pending'),
                        progress['steps'][-1])
        _failed(progress, step, KeyboardInterrupt())
    return progress


def status(env):
    env = _env(env)
    try:
        directory = _directory(env)
        if directory is None:
            return _progress(env)
        progress = _read_progress(directory, env)
        if progress['state'] != 'running':
            return progress
        with _instance_lock(directory) as inactive:
            progress = _read_progress(directory, env)
            return _inactive_progress(progress) if inactive else progress
    except (OSError, ValueError, TypeError, RuntimeError):
        raise SetupError(STATE_ERROR) from None


def _write_progress(directory, progress):
    fd, temporary = tempfile.mkstemp(prefix='.status-', dir=directory)
    try:
        with os.fdopen(fd, 'w', encoding='utf-8') as handle:
            json.dump(dict(progress, version=1) if 'steps' in progress else progress, handle, ensure_ascii=False)
            handle.write('\n')
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, directory / 'status.json')
    finally:
        Path(temporary).unlink(missing_ok=True)


def _failed(progress, step, error):
    state = 'action_required' if isinstance(error, (ActionRequired, KeyboardInterrupt)) else 'failed'
    message = (str(error) if isinstance(error, SetupError) else
               INTERRUPTED if isinstance(error, KeyboardInterrupt) else FAILURES[step['id']])
    progress['state'] = state
    if step['message']:
        summary, _, last = step['message'].rpartition('\n')
        message = f"{summary}\n停止时 · {last}\n{message}".lstrip()
    step.update(state=state, message=message)
    return progress


def _host_port(request, first_hop_sha256, expected_fingerprint=None):
    port = network.ensure_first_hop(request, expected_fingerprint=expected_fingerprint,
                                    expected_first_hop_sha256=first_hop_sha256)
    if type(port) is not int or not 1 <= port <= 65535:
        raise SetupError(FAILURES['first_hop'])
    return port


def _verify_egress(request, ctx, host_port, first_hop_sha256, report):
    report('正在复查宿主首跳')
    if _host_port({**request, 'maintenance': False}, first_hop_sha256) != host_port:
        raise SetupError('首跳监听端口在部署期间发生变化，请重新预览并继续部署。')
    report('正在核对客机出口地址和时区')
    guest.verify_egress(ctx)


def _record_verification(progress, result):
    if not isinstance(result, dict) or result.get('deployed') is not True or result.get('readiness') != 'ready':
        raise SetupError(FAILURES['verify'])
    progress.update(deployed=True, **_readiness(result))
    progress.update(deployment_evidence({'deployed_version': result.get('deployed_version')}))
    progress['verified_at'] = datetime.now(timezone.utc).isoformat(timespec='seconds')
    login = {'ready': '账号已登录', 'pending': '账号待登录', 'unverified': '无法验证账号登录状态'}
    return f"安装及必检项已完成。{login[progress['login']]}。"


@contextmanager
def _run_lock(directory):
    # Briefly tolerate panel reads. Never queue a deployment behind another writer.
    retries = 5
    for attempt in range(retries + 1):
        with _instance_lock(directory, create=True) as acquired:
            if acquired:
                yield True, bool(attempt)
                return
        with _instance_lock(directory) as readable:
            if not readable or attempt == retries:
                yield False, False
                return
        time.sleep(0.04)


def _not_started(progress, step, reason):
    # Only this caller sees the refusal. It must never be persisted as instance progress.
    progress['not_started'] = True
    return _failed(progress, step, ActionRequired(f'本次部署未启动。{reason}'))


def run(request, *, expected_plan=None):
    """Run one confirmed deployment; only legacy callers may join an active deployment."""
    try:
        _select(request)
    except SetupError as error:
        if not isinstance(request, dict):
            raise
        progress = _progress(_env(request.get('env')))
        return _failed(progress, progress['steps'][0], error)

    env = _env(request.get('env'))
    current = status(env)
    progress = _progress(env, 'running')
    steps = iter(progress['steps'])
    next(steps).update(state='complete', message='已核对首跳节点。')
    step = next(steps)

    def busy(active):
        if expected_plan is None and active['state'] == 'running':
            return active
        return _not_started(progress, step, '该实例正在执行其他操作，请稍后重新预览并确认。')

    if current['state'] == 'running':
        return busy(current)
    original = request
    try:
        request = _validated(original)
        plan = _plan(request)
        if expected_plan is not None and expected_plan != plan:
            raise ActionRequired(DRIFT)
        if plan['requires_maintenance'] and not request['maintenance']:
            raise ActionRequired('本次部署需要维护许可，请确认预览中的影响后再继续。')
    except _LedgerConflict as error:
        return _not_started(progress, step, error)
    except Exception as error:
        return _failed(progress, step, error)

    try:
        directory = _directory(env, create=True)
        with _run_lock(directory) as (acquired, waited):
            if not acquired:
                return busy(status(env))
            if request.get('create'):
                try:
                    check_new_ledger(env)
                except ActionRequired as error:
                    return _not_started(progress, step, error)
            previous = _read_progress(directory, env)
            if _inactive_progress(previous) != current:
                return _not_started(progress, step, DRIFT)
            if waited:
                try:
                    if preview(original) != plan:
                        return _not_started(progress, step, DRIFT)
                except SetupError as error:
                    return _not_started(progress, step, error)
            if request.get('create') is False and previous['state'] == 'complete' and not request.get('rebind'):
                return _not_started(progress, step, DRIFT)
            try:
                if not waited and _guest_plan(request, plan['host_port']) != plan['guest']:
                    raise ActionRequired(DRIFT)
                guest_assets.local_assets(request.get('assets', {}))
            except Exception as error:
                if isinstance(error, SetupError) and not isinstance(error, ActionRequired):
                    error = ActionRequired(f'{error} {DRIFT}')
                _failed(progress, step, error)
                if request.get('create'):
                    return progress
                _write_progress(directory, progress)
                return progress
            step.update(state='complete', message='已通过离线预检。')
            host_port = None
            ctx = None
            host_request = {**request, 'maintenance': plan['host_requires_maintenance']}
            first_hop_sha256 = plan['first_hop_sha256']
            def report(message):
                step['message'] = message
                _write_progress(directory, progress)

            actions = (
                lambda: _host_port(host_request, first_hop_sha256, plan.get('fingerprint')),
                lambda: guest.prepare({**request, '_first_hop_sha256': first_hop_sha256}, host_port,
                                      expected_preview=plan['guest'], report=report),
                lambda: guest.create(ctx, report),
                lambda: guest.network(ctx, report),
                lambda: _verify_egress(request, ctx, host_port, first_hop_sha256, report),
                lambda: guest.apps(ctx, report),
                lambda: guest.verify(ctx, report),
            )
            for step, action in zip(steps, actions):
                step['state'] = 'running'
                _write_progress(directory, progress)
                try:
                    result = action()
                    message = step['message'] or '已通过。'
                    if step['id'] == 'first_hop':
                        if result != plan['host_port']:
                            raise ActionRequired(DRIFT)
                        message = '宿主首跳连接通过。'
                    elif step['id'] == 'egress':
                        message = '首跳复查通过，客机出口地址和时区匹配。'
                    elif step['id'] == 'verify':
                        message = (step['message'] + '\n' + _record_verification(progress, result)).strip()
                except (Exception, KeyboardInterrupt) as error:
                    _failed(progress, step, error)
                    break
                if step['id'] == 'first_hop':
                    host_port = result
                elif step['id'] == 'prepare':
                    ctx = result
                step.update(state='complete', message=message)
            else:
                progress['state'] = 'complete'
            _write_progress(directory, progress)
            return progress
    except (OSError, ValueError, TypeError, RuntimeError):
        raise SetupError(STATE_ERROR) from None
