#!/bin/sh
set -eu
state_dir="$(cd -- "$(dirname -- "$0")" && pwd)"
case "${1:-}" in
    --status-record|--egress-json) state_dir="${SANDBOX_DIAGNOSTIC_STATE_DIR:-$state_dir}" ;;
esac
env_file="$state_dir/env.sh"
if [ ! -f "$env_file" ]; then
  printf 'Missing required environment config: %s\n' "$env_file" >&2
  exit 1
fi
unset DASHBOARD_IP_REPUTATION_SOURCE
if [ "${1:-}" = --egress-sample-json ]; then
  BROWSER_VNC_PORT=0
else
  . "$env_file"
  : "${BROWSER_VNC_PORT:?BROWSER_VNC_PORT required in $env_file}"
fi

: "${LIMA_BIN:?LIMA_BIN required in $env_file}"
: "${LIMA_HOME:?LIMA_HOME required in $env_file}"
: "${LIMA_INSTANCE:?LIMA_INSTANCE required in $env_file}"
: "${SSH_HOST:?SSH_HOST required in $env_file}"
: "${GUEST_USER:?GUEST_USER required in $env_file}"
: "${EGRESS_IP:?EGRESS_IP required in $env_file}"
: "${EGRESS_TZ:?EGRESS_TZ required in $env_file}"

export SANDBOX_STATE_DIR="$state_dir"
export SANDBOX_LIMA_BIN="$LIMA_BIN"
export SANDBOX_LIMA_HOME="$LIMA_HOME"
export SANDBOX_LIMA_INSTANCE="$LIMA_INSTANCE"
export SANDBOX_SSH_HOST="$SSH_HOST"
export SANDBOX_GUEST_USER="$GUEST_USER"
export SANDBOX_BROWSER_VNC_PORT="$BROWSER_VNC_PORT"
export SANDBOX_EGRESS_IP="$EGRESS_IP"
export SANDBOX_EGRESS_TZ="$EGRESS_TZ"
export SANDBOX_IP_REPUTATION_SOURCE="${DASHBOARD_IP_REPUTATION_SOURCE:-}"

exec /usr/bin/python3 -I - "$@" <<'PYTHON'
import argparse
from contextlib import suppress
import fcntl
import ipaddress
import json
import os
from pathlib import Path
import re
import select
import shlex
import signal
import socket
import subprocess
import sys
import time
from urllib.parse import urlsplit

state = Path(os.environ['SANDBOX_STATE_DIR'])
lima_home = Path(os.environ['SANDBOX_LIMA_HOME'])
lima = os.environ['SANDBOX_LIMA_BIN']
lima_instance = os.environ['SANDBOX_LIMA_INSTANCE']
ssh_host = os.environ['SANDBOX_SSH_HOST']
guest_user = os.environ['SANDBOX_GUEST_USER']
port = int(os.environ['SANDBOX_BROWSER_VNC_PORT'])
egress_ip = os.environ['SANDBOX_EGRESS_IP']
egress_tz = os.environ['SANDBOX_EGRESS_TZ']

ssh = ['/usr/bin/ssh', '-F', str(lima_home / lima_instance / 'ssh.config'), '-T',
       '-S', 'none', '-o', 'ControlMaster=no', '-o', 'BatchMode=yes',
       '-o', 'ExitOnForwardFailure=yes', '-o', 'ConnectTimeout=5',
       '-o', 'ServerAliveInterval=5', '-o', 'ServerAliveCountMax=2']
remote = [ssh_host, f'sudo -n -u {guest_user} -H -- /home/{guest_user}/.local/bin/claude-browser-session.sh']
address = f'http://127.0.0.1:{port}/vnc.html?autoconnect=true&resize=remote'


def guest(action, **kwargs):
    return subprocess.run([*ssh, *remote, action], text=True, **kwargs)


def vm_running():
    return subprocess.check_output(
        [lima, 'list', '--format', '{{.Status}}', lima_instance],
        env={**os.environ, 'LIMA_HOME': str(lima_home)}, text=True, timeout=10,
    ).strip() == 'Running'


def _clean_meta_str(val, limit):
    if not isinstance(val, str):
        return None
    cleaned = ''.join(ch for ch in val if ch.isprintable()).strip()
    return cleaned[:limit] if cleaned else None


CURL_NETWORK_ERRORS = {6: 'dns_failed', 7: 'connect_failed', 28: 'timeout'}


def egress_sample():
    result = {
        'status': 'unknown',
        'reachability': 'unknown',
        'expected': {'ip': egress_ip, 'timezone': egress_tz},
        'actual': {},
        'reason': 'invalid_response',
        'meta': {'country': None, 'region': None, 'city': None, 'org': None},
        'purity': {'status': 'not_evaluated', 'reason': 'reputation_unconfigured'},
    }
    try:
        response = guest('egress', capture_output=True, timeout=18)
        if response.returncode:
            result['reason'] = {**CURL_NETWORK_ERRORS, 22: 'http_error', 255: 'ssh_failed'}.get(
                response.returncode, 'probe_failed')
            if response.returncode == 22:
                result['reachability'] = 'reachable'
            return result
        result['reachability'] = 'reachable'
        data = json.loads(response.stdout)
        if (not isinstance(data, dict) or not isinstance(data.get('ip'), str)
                or not isinstance(data.get('timezone'), str)
                or not re.fullmatch(r'[A-Za-z0-9_+/-]{1,100}', data['timezone'])):
            return result
        ipaddress.ip_address(data['ip'])
        actual = {'ip': data['ip'], 'timezone': data['timezone']}
        matched = actual == result['expected']
        result['meta'] = {
            'country': _clean_meta_str(data.get('country'), 16),
            'region': _clean_meta_str(data.get('region'), 80),
            'city': _clean_meta_str(data.get('city'), 80),
            'org': _clean_meta_str(data.get('org'), 120),
        }
        # Optional city-level coordinates from this same response. Older samples omit them.
        loc = data.get('loc')
        if isinstance(loc, str) and re.fullmatch(r'-?\d{1,3}(?:\.\d{1,12})?,-?\d{1,3}(?:\.\d{1,12})?', loc):
            lat, lon = map(float, loc.split(','))
            if abs(lat) <= 90 and abs(lon) <= 180:
                result['meta']['loc'] = loc
        result.update(actual=actual, status='pass' if matched else 'fail',
                      reason='matched' if matched else 'mismatch')
    except subprocess.TimeoutExpired:
        result['reason'] = 'guest_timeout'
    except OSError:
        result['reason'] = 'ssh_failed'
    except (ValueError, KeyError, TypeError):
        pass
    return result


def fuckclaude_purity(actual_ip):
    result = {'status': 'unavailable', 'source': 'fuckclaude', 'reason': 'invalid_response'}
    command = (f'sudo -n -u {shlex.quote(guest_user)} -H -- curl -q -4 --noproxy "*" --proto "=https" '
               '--connect-timeout 4 --max-time 10 --max-filesize 32768 -sS '
               '-H "Accept: application/json" -w "\\n%{http_code}" '
               '"https://fuck-claude.vercel.app/api/ip?format=json"')
    try:
        response = subprocess.run([*ssh, ssh_host, command], capture_output=True, timeout=14)
        if response.returncode:
            result['reason'] = CURL_NETWORK_ERRORS.get(response.returncode, 'probe_failed')
            return result
        body, _, code = response.stdout.rpartition(b'\n')
        if code != b'200':
            result['reason'] = 'reputation_rate_limited' if code == b'429' else 'http_error'
            if re.fullmatch(rb'[1-5][0-9]{2}', code):
                result['http_status'] = int(code)
            return result
        data = json.loads(body)
        if not isinstance(data, dict) or 'purity' not in data:
            return result
        if not data.get('ip'):
            result['reason'] = 'reputation_no_ip'
            return result
        if not isinstance(data['ip'], str):
            return result
        if ipaddress.ip_address(data['ip']) != ipaddress.ip_address(actual_ip):
            result['reason'] = 'reputation_ip_mismatch'
            return result
        reports = data.get('sources')
        sources = {}
        for name in ('proxycheck', 'abuseipdb', 'ipwho'):
            entry = reports.get(name) if isinstance(reports, dict) else None
            status = entry.get('status') if isinstance(entry, dict) else None
            sources[name] = status if status in ('ok', 'unconfigured', 'unavailable', 'error') else 'unknown'
        result['sources'] = sources
        score, band = data['purity'], data.get('band')
        notice = (data.get('notice') or {}).get('code')
        if score is None:
            result['reason'] = {
                'unconfigured': 'upstream_unconfigured', 'degraded': 'reputation_degraded',
            }.get(notice, 'reputation_no_score')
        elif (isinstance(reports, dict) and reports and type(score) is int
              and 0 <= score <= 100 and band in ('low', 'medium', 'high')):
            partial = notice in ('partial', 'degraded') or any(
                sources[name] != 'ok' for name in ('proxycheck', 'abuseipdb'))
            return {'status': 'scored', 'source': 'fuckclaude', 'score': score, 'band': band,
                    'partial': partial, 'sources': sources}
    except subprocess.TimeoutExpired:
        result['reason'] = 'timeout'
    except OSError:
        result['reason'] = 'ssh_failed'
    except (ValueError, TypeError, KeyError, AttributeError, RecursionError):
        pass
    return result


def dashboard_egress():
    sample = egress_sample()
    if os.environ.get('SANDBOX_IP_REPUTATION_SOURCE') == 'fuckclaude':
        ip = sample['actual'].get('ip')
        sample['purity'] = fuckclaude_purity(ip) if ip else {'status': 'not_evaluated', 'reason': 'missing_egress_ip'}
    if sample['status'] in ('pass', 'fail') or sample['reason'] in ('ssh_failed', 'guest_timeout'):
        return sample
    # Use the same confined guest account. A numeric HTTPS target is independent of ipinfo and DNS.
    command = (f'sudo -n -u {shlex.quote(guest_user)} -H -- curl -q -4 --noproxy "*" --proto "=https" '
               '--connect-timeout 4 --max-time 8 -sS -o /dev/null https://1.1.1.1/cdn-cgi/trace')
    try:
        backup = subprocess.run([*ssh, ssh_host, command], capture_output=True, timeout=12)
        reason = {**CURL_NETWORK_ERRORS, 0: 'http_response', 255: 'ssh_failed'}.get(
            backup.returncode, 'probe_failed')
    except (OSError, subprocess.TimeoutExpired):
        reason = 'guest_probe_failed'
    sample['fallback_reason'] = reason
    if reason == 'http_response':
        sample['reachability'] = 'reachable'
    elif reason in CURL_NETWORK_ERRORS.values() and sample['reason'] in CURL_NETWORK_ERRORS.values():
        sample['reachability'] = 'unreachable'
    return sample


def egress_gate():
    if egress_sample()['status'] == 'pass':
        print(f'US residential VPS egress verified: {egress_ip} / {egress_tz}', flush=True)
        return
    raise RuntimeError('US residential VPS egress verification failed. No graphical session or tunnel was started.')


def host_listening():
    try:
        with socket.create_connection(('127.0.0.1', port), timeout=0.5):
            return True
    except ConnectionRefusedError:
        return False


def take_lock(lock):
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        return True
    except BlockingIOError:
        return False


def interrupted(signum, _frame):
    raise SystemExit(128 + signum)


def view(url):
    for sig in (signal.SIGINT, signal.SIGHUP, signal.SIGTERM):
        signal.signal(sig, interrupted)
    forward = f'127.0.0.1:{port}:127.0.0.1:{port}'
    with subprocess.Popen(
        [*ssh, '-L', forward, *remote, 'attach'],
        stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True, start_new_session=True,
    ) as tunnel:
        try:
            tunnel.stdin.write(url + '\n')
            tunnel.stdin.flush()
            if not select.select([tunnel.stdout], [], [], 42)[0]:
                raise RuntimeError('The SSH graphical session timed out.')
            password = tunnel.stdout.readline().rstrip('\n')
            if not re.fullmatch(r'[A-Za-z0-9_-]{8}', password):
                raise RuntimeError('Could not start the SSH graphical session.')
            print(address, flush=True)
            if sys.stdout.isatty():
                with open('/dev/tty', 'w') as terminal:
                    terminal.write(f'One-time VNC password: {password}\nPress Ctrl+C here or quit Firefox to stop.\n')
                subprocess.run(['/usr/bin/open', address], check=True, timeout=10)
            return tunnel.wait()
        finally:
            # EOF releases the guest session even if this launcher is killed unexpectedly.
            for sig in (signal.SIGINT, signal.SIGHUP, signal.SIGTERM):
                signal.signal(sig, signal.SIG_IGN)
            with suppress(BrokenPipeError):
                tunnel.stdin.close()
            try:
                tunnel.wait(timeout=9)
            except subprocess.TimeoutExpired:
                tunnel.kill()
                tunnel.wait()


def main():
    if sys.argv[1:] == ['--egress-sample-json']:
        print(json.dumps({'status': egress_sample()['status']}))
        return 0
    parser = argparse.ArgumentParser(prog='ctl.sh browser')
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument('--check-only', action='store_true')
    modes.add_argument('--status', action='store_true', help=argparse.SUPPRESS)
    modes.add_argument('--status-record', action='store_true', help=argparse.SUPPRESS)
    modes.add_argument('--egress', action='store_true', help=argparse.SUPPRESS)
    modes.add_argument('--egress-json', action='store_true', help=argparse.SUPPRESS)
    modes.add_argument('--stop', action='store_true', help=argparse.SUPPRESS)
    parser.add_argument('url', nargs='?')
    args = parser.parse_args()
    if args.url is None:
        args.url = 'about:home'
    else:
        parsed = urlsplit(args.url)
        if parsed.scheme not in ('http', 'https') or not parsed.hostname or re.search(r'[\x00-\x20\x7f]', args.url):
            parser.error('expected an HTTP or HTTPS URL')

    if args.status or args.status_record:
        status = 'unavailable'
        inv_id = ''
        try:
            if vm_running():
                if args.status_record:
                    q_user = shlex.quote(guest_user)
                    q_script = shlex.quote(f'/home/{guest_user}/.local/bin/claude-browser-session.sh')
                    cmd = (
                        f'st=$(sudo -n -u {q_user} -H -- {q_script} status) || exit $?; '
                        f'printf "%s\\n" "$st"; '
                        f'if [ "$st" = active ]; then '
                        f'uid=$(id -u {q_user}) && '
                        f'sudo -n -u {q_user} -H -- env "XDG_RUNTIME_DIR=/run/user/$uid" '
                        f'systemctl --user show -p InvocationID --value claude-browser.service 2>/dev/null || true; '
                        f'fi'
                    )
                    result = subprocess.run([*ssh, ssh_host, cmd], capture_output=True, text=True, timeout=10)
                    lines = [ln.strip() for ln in result.stdout.splitlines() if ln.strip()]
                    if result.returncode == 0 and lines and lines[0] in ('active', 'inactive'):
                        status = lines[0]
                        if status == 'active' and len(lines) >= 2 and re.fullmatch(r'[A-Za-z0-9_-]{1,64}', lines[1]):
                            inv_id = lines[1]
                else:
                    result = guest('status', capture_output=True, timeout=10)
                    if result.returncode == 0 and result.stdout.strip() in ('active', 'inactive'):
                        status = result.stdout.strip()
            else:
                status = 'inactive'
        except (OSError, subprocess.SubprocessError):
            pass
        if args.status_record:
            verdict = 'unknown' if status == 'unavailable' else 'info'
            print(f'check\tbrowser\t{verdict}\t{status}\t{inv_id}')
        else:
            print(f'VM browser session: {status}')
        return int(status == 'unavailable')
    running = vm_running()
    if args.egress_json:
        fallback = {'status': 'not_run', 'reason': 'vm_not_running',
                    'purity': {'status': 'not_evaluated', 'reason': 'vm_not_running'}}
        print(json.dumps(dashboard_egress() if running else fallback))
        return 0
    if args.egress:
        if not running:
            raise RuntimeError(f'Start the {lima_instance} VM before checking egress.')
        egress_gate()
        return 0
    if not running and not args.stop:
        raise RuntimeError(f'Start the {lima_instance} VM before opening Firefox.')
    if not args.stop:
        egress_gate()
    if args.check_only:
        guest('check', check=True, timeout=10)
        if host_listening():
            raise RuntimeError(f'Host port {port} is already listening.')
        print('Native ARM64 Firefox verified. Host and VM graphical ports are idle.')
        return 0

    with os.fdopen(os.open(state / '.browser.lock', os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600), 'r+b') as lock:
        if args.stop:
            if running:
                guest('stop', check=True, timeout=35)
            deadline = time.monotonic() + 12
            while not take_lock(lock):
                if time.monotonic() >= deadline:
                    raise RuntimeError('Timed out waiting for the temporary SSH tunnel to stop.')
                time.sleep(0.5)
                if running:
                    guest('stop', check=True, timeout=35)
            if host_listening():
                raise RuntimeError(f'Host port {port} is still occupied.')
            return 0
        if not take_lock(lock):
            guest('open', input=args.url + '\n', check=True, timeout=42)
            print('Opened a new tab in the running VM Firefox session.')
            print(address)
            return 0
        return view(args.url)


try:
    sys.exit(main())
except (OSError, RuntimeError, ValueError, subprocess.SubprocessError) as error:
    print(f'Firefox session: {error}', file=sys.stderr)
    sys.exit(1)
PYTHON
