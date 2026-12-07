#!/bin/sh
set -eu
state_dir="$(cd -- "$(dirname -- "$0")" && pwd)"
env_file="$state_dir/env.sh"
if [ ! -f "$env_file" ]; then
  printf 'Missing required environment config: %s\n' "$env_file" >&2
  exit 1
fi
. "$env_file"

# Minimal fields required even for emergency vm-stop / tunnel-stop
: "${ENV_NAME:?ENV_NAME required in $env_file}"
: "${LIMA_BIN:?LIMA_BIN required in $env_file}"
: "${LIMA_HOME:?LIMA_HOME required in $env_file}"
: "${LIMA_INSTANCE:?LIMA_INSTANCE required in $env_file}"

case "${1:-}" in
  vm-stop|tunnel-stop) ;;
  *)
    : "${SSH_HOST:?SSH_HOST required in $env_file}"
    : "${ORCA_ENV:?ORCA_ENV required in $env_file}"
    : "${GUEST_USER:?GUEST_USER required in $env_file}"
    : "${GUEST_UID:?GUEST_UID required in $env_file}"
    : "${HOST_PROXY_PORT:?HOST_PROXY_PORT required in $env_file}"
    : "${VM_TUNNEL_PORT:?VM_TUNNEL_PORT required in $env_file}"
    : "${EGRESS_IP:?EGRESS_IP required in $env_file}"
    : "${EGRESS_TZ:?EGRESS_TZ required in $env_file}"
    : "${BLACKOUT_START_HOUR:?BLACKOUT_START_HOUR required in $env_file}"
    : "${BLACKOUT_END_HOUR:?BLACKOUT_END_HOUR required in $env_file}"
    ;;
esac

env_name="$ENV_NAME"
lima="$LIMA_BIN"
lima_home="$LIMA_HOME"
lima_instance="$LIMA_INSTANCE"
ssh_host="${SSH_HOST:-}"
orca_env="${ORCA_ENV:-}"
guest_user="${GUEST_USER:-}"
guest_uid="${GUEST_UID:-}"
host_proxy_port="${HOST_PROXY_PORT:-}"
vm_tunnel_port="${VM_TUNNEL_PORT:-}"
vds_ip="${EGRESS_IP:-}"
egress_tz="${EGRESS_TZ:-}"
blackout_start_hour="${BLACKOUT_START_HOUR:-}"
blackout_end_hour="${BLACKOUT_END_HOUR:-}"

label="local.$env_name.proxy-tunnel"
vm_label="local.$env_name.vm"
schedule_label="local.$env_name.schedule"
domain="gui/$(id -u)"
plist="$HOME/Library/LaunchAgents/$label.plist"
vm_plist="$HOME/Library/LaunchAgents/$vm_label.plist"
schedule_plist="$HOME/Library/LaunchAgents/$schedule_label.plist"
browser_script="$state_dir/open-claude-browser.sh"
tunnel_flag="$state_dir/.tunnel-enabled"
override_file="$state_dir/.schedule-override"
schedule_lock="$state_dir/.schedule.lock"
schedule_log="$state_dir/schedule.log"
drain_stamp="$state_dir/.drain-notified-date"
orca_cli="${ORCA_CLI_COMMAND:-/Applications/Orca.app/Contents/Resources/bin/orca}"
ssh_config="$lima_home/$lima_instance/ssh.config"

vm_state() {
  st=$(LIMA_HOME="$lima_home" "$lima" list --format '{{.Status}}' "$lima_instance") || return 1
  [ -n "$st" ] || return 1
  printf '%s\n' "$st"
}

vm_ssh() {
  /usr/bin/ssh -nT -F "$ssh_config" -S none -o ControlMaster=no \
    -o BatchMode=yes -o ConnectTimeout=2 -o ServerAliveInterval=2 \
    -o ServerAliveCountMax=2 "$ssh_host" "$@"
}

tunnel_listening() {
  vm_ssh "ports=\$(ss -H -ltn \"src 127.0.0.1 and sport = :$vm_tunnel_port\") || exit 2; test -n \"\$ports\""
}

agent_status() {
  if details=$(launchctl print "$domain/$1" 2>/dev/null); then
    printf '%s\n' "$details" | awk '
      /^\t(state|pid|last exit code) = / { print }
      /^\tstate = running$/ { running = 1 }
      END { exit !running }
    '
  else
    printf '%s\n' '  stopped (unloaded)'
    return 1
  fi
}

tunnel_stop() {
  trc=0
  rm -f "$tunnel_flag" || trc=1
  if launchctl print "$domain/$label" >/dev/null 2>&1; then
    launchctl bootout "$domain/$label" || trc=1
  fi
  return "$trc"
}

tunnel_start() {
  if ! schedule_gate_eval --quiet; then
    schedule_gate_eval >&2 || true
    return 1
  fi
  (umask 077 && : >"$tunnel_flag")
  if ! launchctl print "$domain/$label" >/dev/null 2>&1; then
    launchctl bootstrap "$domain" "$plist"
  fi
  if ! agent_status "$label" >/dev/null 2>&1; then
    launchctl kickstart "$domain/$label" >/dev/null 2>&1 || true
  fi
}

schedule_log_msg() {
  ts=$(TZ="$egress_tz" date '+%Y-%m-%d %H:%M:%S %Z' 2>/dev/null || printf 'unknown-time')
  msg="$ts $*"
  (
    umask 077
    if [ -f "$schedule_log" ] && [ "$(wc -c <"$schedule_log" 2>/dev/null || echo 0)" -gt 102400 ]; then
      (tail -n 200 "$schedule_log" >"$schedule_log.tmp" && mv -f "$schedule_log.tmp" "$schedule_log") 2>/dev/null \
        || rm -f "$schedule_log.tmp" 2>/dev/null || true
    fi
    printf '%s\n' "$msg" >>"$schedule_log"
  ) 2>/dev/null || printf '%s (schedule.log unwritable)\n' "$msg" >&2 || true
}

# Evaluates EGRESS_TZ blackout window and optional TTL override.
# Modes: gate [--quiet] [--now EPOCH] (also prunes expired/corrupt override) | status [--now EPOCH] | set-override <dur|until-open> [--now EPOCH]
schedule_py() {
  /usr/bin/python3 -I - "$override_file" "$egress_tz" "$blackout_start_hour" "$blackout_end_hour" "$state_dir/ctl.sh" "$@" <<'PY'
from datetime import datetime, timedelta
import json
import os
from pathlib import Path
import re
import sys
import time
from zoneinfo import ZoneInfo

override_path = Path(sys.argv[1])
tz_name = sys.argv[2]
try:
    BLACKOUT_START_HOUR = int(sys.argv[3])
    BLACKOUT_END_HOUR = int(sys.argv[4])
except ValueError:
    print("BLACKOUT_START_HOUR and BLACKOUT_END_HOUR must be integers in 0..23.", file=sys.stderr)
    sys.exit(2)
if not (0 <= BLACKOUT_START_HOUR <= 23 and 0 <= BLACKOUT_END_HOUR <= 23) or BLACKOUT_START_HOUR == BLACKOUT_END_HOUR:
    print(f"Invalid blackout hours ({BLACKOUT_START_HOUR}, {BLACKOUT_END_HOUR}): require 0..23 and start != end.", file=sys.stderr)
    sys.exit(2)
ctl_path = sys.argv[5]
TZ = ZoneInfo(tz_name)
MAX_OVERRIDE_SECS = 8 * 3600

args = sys.argv[6:]
if not args:
    sys.exit(64)
cmd = args[0]
rest = args[1:]

quiet = False
now_epoch = None
positional = []
i = 0
while i < len(rest):
    if rest[i] == "--quiet":
        quiet = True
        i += 1
    elif rest[i] == "--now" and i + 1 < len(rest):
        now_epoch = int(rest[i + 1])
        i += 2
    else:
        positional.append(rest[i])
        i += 1

if now_epoch is None:
    now_epoch = int(time.time())

now_local = datetime.fromtimestamp(now_epoch, tz=TZ)
if BLACKOUT_START_HOUR < BLACKOUT_END_HOUR:
    in_blackout = BLACKOUT_START_HOUR <= now_local.hour < BLACKOUT_END_HOUR
else:
    in_blackout = now_local.hour >= BLACKOUT_START_HOUR or now_local.hour < BLACKOUT_END_HOUR

def read_override(prune=False):
    if not override_path.exists():
        return None
    try:
        raw = override_path.read_text(encoding="utf-8").strip()
        data = json.loads(raw)
        exp = int(data["expires_at"])
    except Exception:
        if prune:
            try:
                override_path.unlink(missing_ok=True)
            except OSError:
                pass
        return None
    if exp <= now_epoch:
        if prune:
            try:
                override_path.unlink(missing_ok=True)
            except OSError:
                pass
        return None
    return exp

def next_open_epoch(dt_local):
    target_date = dt_local.date() if dt_local.hour < BLACKOUT_END_HOUR else (dt_local.date() + timedelta(days=1))
    target_dt = datetime(target_date.year, target_date.month, target_date.day, BLACKOUT_END_HOUR, 0, 0, tzinfo=TZ)
    return int(target_dt.timestamp())

if cmd == "set-override":
    if len(positional) != 1:
        print("Usage: override <duration (e.g. 30m, 2h) | until-open>", file=sys.stderr)
        sys.exit(64)
    spec = positional[0].strip().lower()
    if spec == "until-open":
        if not in_blackout:
            print(f"Currently outside blackout window ({now_local.strftime('%Y-%m-%d %H:%M:%S %Z')}); override not needed.", file=sys.stderr)
            sys.exit(2)
        exp = next_open_epoch(now_local)
    else:
        m = re.fullmatch(r"(\d+)([mh])", spec)
        if not m:
            print(f"Invalid duration {spec!r}. Use e.g. 30m, 2h, or until-open.", file=sys.stderr)
            sys.exit(64)
        amount = int(m.group(1))
        unit = m.group(2)
        secs = amount * (3600 if unit == "h" else 60)
        if secs <= 0 or secs > MAX_OVERRIDE_SECS:
            print("Override duration must be between 1m and 8h.", file=sys.stderr)
            sys.exit(64)
        exp = now_epoch + secs
    exp_local = datetime.fromtimestamp(exp, tz=TZ)
    payload = json.dumps({
        "created_at": now_epoch,
        "expires_at": exp,
        "expires_tz": exp_local.isoformat(),
    }, ensure_ascii=False)
    tmp_path = override_path.with_name(override_path.name + f".tmp.{os.getpid()}")
    fd = os.open(str(tmp_path), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    try:
        os.write(fd, (payload + "\n").encode("utf-8"))
    finally:
        os.close(fd)
    os.replace(tmp_path, override_path)
    print(f"Override active until {exp_local.strftime('%Y-%m-%d %H:%M:%S %Z')} (epoch {exp})")
    sys.exit(0)

exp = read_override(prune=(cmd == "gate"))
allowed = (not in_blackout) or (exp is not None)
window_span = f"{BLACKOUT_START_HOUR:02d}:00-{BLACKOUT_END_HOUR:02d}:00"
open_span = f"{BLACKOUT_END_HOUR:02d}:00-24:00" if BLACKOUT_START_HOUR == 0 else f"{BLACKOUT_END_HOUR:02d}:00-{BLACKOUT_START_HOUR:02d}:00"
window_label = f"blackout ({window_span})" if in_blackout else f"open ({open_span})"
if exp is not None:
    exp_local = datetime.fromtimestamp(exp, tz=TZ)
    rem_mins = max(1, (exp - now_epoch + 59) // 60)
    override_label = f"active until {exp_local.strftime('%H:%M %Z')} ({rem_mins}m left)"
else:
    override_label = "none"

if cmd == "gate":
    if allowed:
        if not quiet:
            reason = "override" if in_blackout else "open"
            print(f"ALLOWED ({reason}) | {tz_name}={now_local.strftime('%Y-%m-%d %H:%M:%S %Z')} | override={override_label}")
        sys.exit(0)
    else:
        if not quiet:
            print(
                f"Blocked by {tz_name} blackout window ({window_span}; current: "
                f"{now_local.strftime('%Y-%m-%d %H:%M:%S %Z')}). "
                f"Run '{ctl_path} override <2h|until-open>' "
                f"to grant a temporary exception."
            )
        sys.exit(1)

if cmd == "status":
    desired = "allow" if allowed else "blackout"
    print(f"{now_local.strftime('%Y-%m-%d %H:%M:%S %Z')} | window={window_label} | desired={desired} | override={override_label}")
    sys.exit(0)

if cmd == "tz-date":
    print(now_local.strftime("%Y-%m-%d"))
    sys.exit(0)

sys.exit(64)
PY
}

schedule_gate_eval() {
  schedule_py gate "$@"
}

# Detect active claude or VM Firefox sessions owned by reviewer.
# Prints comma-separated active session kinds (or empty line if idle); exits 0 on verified check, 2 if SSH unavailable.
vm_active_sessions() {
  vm_ssh "guest_user='$guest_user' guest_uid='$guest_uid'; "'
    /usr/bin/python3 -I - "$guest_user" "$guest_uid" <<'\''PY'\''
import os
import pwd
import subprocess
import sys
from pathlib import Path

guest_user = sys.argv[1]
guest_uid = sys.argv[2]
reviewer_uid = pwd.getpwnam(guest_user).pw_uid
active = set()

for entry in Path("/proc").iterdir():
    if not entry.name.isdigit():
        continue
    try:
        st = entry.stat()
    except OSError:
        continue
    if st.st_uid != reviewer_uid:
        continue
    try:
        comm = (entry / "comm").read_text(encoding="utf-8", errors="replace").strip()
        raw_cmd = (entry / "cmdline").read_bytes()
        argv = [p.decode("utf-8", errors="replace") for p in raw_cmd.split(b"\x00") if p]
    except OSError:
        continue
    if not argv:
        continue
    argv0_base = os.path.basename(argv[0])
    joined = " ".join(argv)
    if comm == "claude" or argv0_base == "claude" or "/.local/share/claude/versions/" in joined or "/.local/bin/claude" in argv[0]:
        active.add("claude")
    if comm in ("firefox", "firefox-bin", "MainThread") and ("/firefox" in joined or argv0_base in ("firefox", "firefox-bin")):
        active.add("firefox")

proc = subprocess.run(
    ["sudo", "-n", "-u", guest_user, "-H", "--", "env", f"XDG_RUNTIME_DIR=/run/user/{guest_uid}",
     "systemctl", "--user", "is-active", "--quiet", "claude-browser.service"],
    capture_output=True, timeout=5,
)
if proc.returncode == 0:
    active.add("firefox")

if active:
    print(",".join(sorted(active)))
PY
  ' || return 2
}

notify_drain_once() {
  active_kinds="$1"
  today_tz=$(schedule_py tz-date) || today_tz=""
  if [ -n "$today_tz" ] && [ -f "$drain_stamp" ] && [ "$(cat "$drain_stamp" 2>/dev/null || true)" = "$today_tz" ]; then
    return 0
  fi
  (umask 077 && printf '%s\n' "$today_tz" >"$drain_stamp") 2>/dev/null || true
  schedule_log_msg "[blackout] deferring vm-stop: active session(s) detected ($active_kinds)"
  /usr/bin/osascript - "$env_name" "$active_kinds" <<'APPLESCRIPT' >/dev/null 2>&1 || true
on run argv
  set envName to item 1 of argv
  set kinds to item 2 of argv
  display notification "检测到活跃会话 (" & kinds & ")，将在结束后自动关机；如需强制关闭请运行 ctl.sh vm-stop" with title envName & " VM 延迟关机"
end run
APPLESCRIPT
}

schedule_reconcile_unlocked() {
  if schedule_py gate --quiet; then
    rm -f "$drain_stamp" 2>/dev/null || true
    state=$(vm_state 2>/dev/null || printf 'unavailable')
    if [ "$state" = Running ] && [ -f "$tunnel_flag" ] && agent_status "$label" >/dev/null 2>&1; then
      return 0
    fi
    schedule_log_msg "[allow] reconciling VM and tunnel up (vm=$state)"
    if err_out=$("$0" vm-start 2>&1 >/dev/null); then
      schedule_log_msg "[allow] VM and tunnel ready"
      return 0
    else
      err_tail=$(printf '%s\n' "$err_out" | tail -n 3 | tr '\n' ' ')
      schedule_log_msg "[allow] vm-start failed; will retry on next tick: ${err_tail:-no stderr}"
      return 1
    fi
  else
    vm_err_file=""
    vm_err_tail=""
    vm_state_ok=1
    if vm_err_file=$(mktemp "${TMPDIR:-/tmp}/agent-sandbox-vmstate.XXXXXX" 2>/dev/null); then
      trap 'rm -f "$vm_err_file"' EXIT
      if ! state=$(vm_state 2>"$vm_err_file"); then
        vm_state_ok=0
        vm_err_tail=$(tail -n 3 "$vm_err_file" 2>/dev/null | tr '\n' ' ')
      fi
      rm -f "$vm_err_file" 2>/dev/null || true
      trap - EXIT
    else
      if ! state=$(vm_state 2>/dev/null); then
        vm_state_ok=0
        vm_err_tail="mktemp unavailable"
      fi
    fi
    if [ "$vm_state_ok" -eq 0 ]; then
      [ -n "$vm_err_tail" ] || vm_err_tail=$(printf '%s\n' "$state" | tail -n 3 | tr '\n' ' ')
      schedule_log_msg "[blackout] vm_state query failed (${vm_err_tail:-no stderr}); cutting tunnel fail-closed"
      if ! err_out=$(tunnel_stop 2>&1); then
        err_tail=$(printf '%s\n' "$err_out" | tail -n 3 | tr '\n' ' ')
        schedule_log_msg "[blackout] tunnel_stop also failed after vm_state error: ${err_tail:-no stderr}"
      fi
      return 1
    fi
    if [ "$state" != Running ]; then
      rm -f "$drain_stamp" 2>/dev/null || true
      brc=0
      if [ -f "$tunnel_flag" ] || launchctl print "$domain/$label" >/dev/null 2>&1; then
        if ! err_out=$(tunnel_stop 2>&1); then
          err_tail=$(printf '%s\n' "$err_out" | tail -n 3 | tr '\n' ' ')
          schedule_log_msg "[blackout] tunnel_stop failed while VM state=$state: ${err_tail:-no stderr}"
          brc=1
        fi
      fi
      if launchctl print "$domain/$vm_label" >/dev/null 2>&1; then
        if ! err_out=$(launchctl bootout "$domain/$vm_label" 2>&1); then
          err_tail=$(printf '%s\n' "$err_out" | tail -n 3 | tr '\n' ' ')
          schedule_log_msg "[blackout] bootout $vm_label failed while VM state=$state: ${err_tail:-no stderr}"
          brc=1
        fi
      fi
      return "$brc"
    fi

    active_sessions=""
    if active_sessions=$(vm_active_sessions 2>/dev/null); then
      if [ -n "$active_sessions" ]; then
        notify_drain_once "$active_sessions"
        return 0
      fi
      rm -f "$drain_stamp" 2>/dev/null || true
      schedule_log_msg "[blackout] VM idle; executing vm-stop"
      if err_out=$("$0" vm-stop 2>&1 >/dev/null); then
        schedule_log_msg "[blackout] VM and tunnel stopped"
        return 0
      else
        err_tail=$(printf '%s\n' "$err_out" | tail -n 3 | tr '\n' ' ')
        schedule_log_msg "[blackout] vm-stop returned non-zero; will retry on next tick: ${err_tail:-no stderr}"
        return 1
      fi
    else
      # VM is Running but SSH check failed: cut egress tunnel immediately (fail-closed) and retry VM check next tick
      schedule_log_msg "[blackout] VM running but SSH session probe unavailable; cutting tunnel fail-closed and retrying next tick"
      if ! err_out=$(tunnel_stop 2>&1); then
        err_tail=$(printf '%s\n' "$err_out" | tail -n 3 | tr '\n' ' ')
        schedule_log_msg "[blackout] tunnel_stop failed while SSH session probe unavailable: ${err_tail:-no stderr}"
      fi
      return 1
    fi
  fi
}

schedule_reconcile() {
  notify_busy="${1:-}"
  /usr/bin/python3 -I - "$schedule_lock" "$0" "$notify_busy" <<'PY'
import fcntl, os, subprocess, sys

lock_path, ctl_path, notify_busy = sys.argv[1], sys.argv[2], sys.argv[3]
fd = os.open(lock_path, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600)
try:
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        if notify_busy == "--notify-busy":
            print("Reconcile already in progress; override state saved and will apply on next 60s tick.", file=sys.stderr)
        sys.exit(0)
    res = subprocess.run([ctl_path, "_schedule-reconcile-locked"])
    sys.exit(res.returncode)
finally:
    os.close(fd)
PY
}

vm_services_status() {
  vm_ssh "guest_user='$guest_user' guest_uid='$guest_uid' vm_tunnel_port='$vm_tunnel_port'; "'
    rc=0
    for unit in nftables.service systemd-networkd.service mihomo.service; do
      state=$(systemctl show -p ActiveState --value "$unit") || state=unavailable
      [ "$state" = active ] || rc=1
      printf "  %s: %s\n" "$unit" "${state:-unavailable}"
    done
    state=$(sudo -n -u "$guest_user" -H -- env "XDG_RUNTIME_DIR=/run/user/$guest_uid" systemctl --user show -p ActiveState --value orca-serve.service) || state=unavailable
    [ "$state" = active ] || rc=1
    printf "  orca-serve.service: %s\n" "${state:-unavailable}"
    sudo -n -u "$guest_user" -H -- /usr/bin/python3 -I - "$guest_user" <<'\''ORCA_PY'\'' || rc=1
import json, sqlite3, sys
guest_user = sys.argv[1]
try:
    conn = sqlite3.connect(f"file:/home/{guest_user}/.config/orca/profiles/local-default/profile-state.db?mode=ro", uri=True)
    row = conn.execute("SELECT payload FROM profile_state_documents WHERE domain=?", ("settings",)).fetchone()
    conn.close()
    if not row:
        print("  orca claudeOAuthUsageEnabled: missing [FAIL]")
        sys.exit(1)
    val = json.loads(row[0]).get("claudeOAuthUsageEnabled")
    if val is False:
        print("  orca claudeOAuthUsageEnabled: false (verified)")
        sys.exit(0)
    print(f"  orca claudeOAuthUsageEnabled: {val!r} [FAIL: expected false]")
    sys.exit(1)
except Exception as err:
    print(f"  orca claudeOAuthUsageEnabled: unavailable ({err})")
    sys.exit(1)
ORCA_PY
    /usr/bin/python3 -I - "$vm_tunnel_port" <<'\''PY'\'' || rc=1
import pwd
import re
import subprocess
import sys
from pathlib import Path

tunnel_port = sys.argv[1]

def norm(text, uid_map):
    lines = []
    started = False
    for raw in text.splitlines():
        line = " ".join(raw.strip().split())
        if not line:
            continue
        if not started:
            if line == "table inet claude_egress {":
                started = True
            else:
                continue
        line = re.sub(r"\bcounter packets \d+ bytes \d+\b", "counter", line)
        for name, uid in uid_map.items():
            line = line.replace(f"meta skuid \"{name}\"", f"meta skuid {uid}")
            line = line.replace(f"meta skuid != \"{name}\"", f"meta skuid != {uid}")
        lines.append(line)
    return lines

try:
    mihomo_uid = pwd.getpwnam("mihomo").pw_uid
    net_uid = pwd.getpwnam("systemd-network").pw_uid
    uid_map = {"mihomo": mihomo_uid, "systemd-network": net_uid}
    conf_text = Path("/etc/nftables.conf").read_text(encoding="utf-8")
    proc = subprocess.run(
        ["sudo", "-n", "nft", "list", "table", "inet", "claude_egress"],
        capture_output=True, text=True, timeout=5,
    )
    if proc.returncode != 0:
        print("  nftables kernel rules (inet claude_egress): missing or unavailable")
        sys.exit(1)
    live = norm(proc.stdout, uid_map)
    conf = norm(conf_text, uid_map)
    required = [
        "type filter hook output priority filter; policy drop;",
        "meta nfproto ipv6 counter drop",
        f"oifname \"lo\" ip daddr 127.0.0.1 tcp dport {tunnel_port} meta skuid != {mihomo_uid} counter reject with tcp reset",
        f"udp dport 53 meta skuid != {mihomo_uid} counter drop",
        f"tcp dport 53 meta skuid != {mihomo_uid} counter drop",
        "oifname \"tun0\" meta l4proto udp counter drop",
        "counter drop",
    ]
    missing = [rule for rule in required if rule not in live]
    if missing:
        print("  nftables kernel rules (inet claude_egress): mismatch (missing required rules)")
        sys.exit(1)
    if live != conf:
        print("  nftables kernel rules (inet claude_egress): mismatch (differs from /etc/nftables.conf)")
        sys.exit(1)
    print("  nftables kernel rules (inet claude_egress): verified (policy drop, matches /etc/nftables.conf)")
except Exception:
    print("  nftables kernel rules (inet claude_egress): unavailable")
    sys.exit(1)
PY
    exit "$rc"
  '
}

clash_first_hop_status() {
  /usr/bin/python3 -I - "$vds_ip" <<'PY'
from collections import Counter
import http.client
import ipaddress
import json
import os
from pathlib import Path
import socket
import sys

vds_ip = sys.argv[1]
target_addr = ipaddress.ip_address(vds_ip)
cfg_path = Path.home() / "Library/Application Support/io.github.clash-verge-rev.clash-verge-rev/clash-verge.yaml"

candidates = [f"/var/run/clash-verge-service/users/{os.getuid()}/verge-mihomo.sock"]
secret = ""
if cfg_path.is_file():
    for raw in cfg_path.read_text(encoding="utf-8", errors="replace").splitlines():
        if raw.startswith("external-controller-unix:"):
            val = raw.split(":", 1)[1].strip().strip("'\"")
            if val and val not in candidates:
                candidates.append(val)
        elif raw.startswith("secret:"):
            secret = raw.split(":", 1)[1].strip().strip("'\"")

sock_path = next((p for p in candidates if os.path.exists(p)), None)
if not sock_path:
    print(f"Host Clash first-hop ({vds_ip}): unavailable (control socket not found)")
    sys.exit(1)

class UnixHTTP(http.client.HTTPConnection):
    def __init__(self, path):
        super().__init__("localhost", timeout=3)
        self._path = path
    def connect(self):
        s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        s.settimeout(self.timeout)
        s.connect(self._path)
        self.sock = s

headers = {"Authorization": f"Bearer {secret}"} if secret else {}

def api_get(endpoint):
    conn = UnixHTTP(sock_path)
    try:
        conn.request("GET", endpoint, headers=headers)
        resp = conn.getresponse()
        body = resp.read().decode("utf-8", errors="replace")
        if resp.status != 200:
            raise RuntimeError(f"HTTP {resp.status}")
        return json.loads(body)
    finally:
        conn.close()

try:
    cfg_resp = api_get("/configs")
    rules_resp = api_get("/rules")
    proxies_resp = api_get("/proxies")
    conns_resp = api_get("/connections")
    if (
        not isinstance(cfg_resp, dict)
        or not isinstance(rules_resp, dict)
        or not isinstance(rules_resp.get("rules"), list)
        or not isinstance(proxies_resp, dict)
        or not isinstance(proxies_resp.get("proxies"), dict)
        or not isinstance(conns_resp, dict)
        or not isinstance(conns_resp.get("connections"), list)
    ):
        raise RuntimeError("malformed Clash API response")
    raw_mode = cfg_resp.get("mode")
    if not isinstance(raw_mode, str):
        raise RuntimeError("malformed Clash mode")
    mode = raw_mode.strip().lower()
    rules = rules_resp["rules"]
    proxies = proxies_resp["proxies"]
    conns = conns_resp["connections"]
except Exception as err:
    print(f"Host Clash first-hop ({vds_ip}): unavailable ({err})")
    sys.exit(1)

DOMAIN_ONLY_RULES = {
    "DOMAIN", "DOMAINSUFFIX", "DOMAINKEYWORD",
    "DOMAINREGEX", "DOMAINWILDCARD", "GEOSITE",
}
FORBIDDEN_PROXY_TYPES = {"DIRECT", "REJECT", "REJECTDROP", "COMPATIBLE", "PASS"}
GROUP_PROXY_TYPES = {"SELECTOR", "URLTEST", "FALLBACK", "LOADBALANCE", "RELAY"}
is_non_lan_ip = not (
    target_addr.is_private
    or target_addr.is_loopback
    or target_addr.is_link_local
    or target_addr.is_multicast
    or target_addr.is_reserved
    or target_addr.is_unspecified
)

matched = None
shadow_reason = None
for idx, rule in enumerate(rules):
    if not isinstance(rule, dict):
        shadow_reason = f"rule[{idx}] malformed"
        break
    extra = rule.get("extra")
    if extra is not None:
        if not isinstance(extra, dict):
            shadow_reason = f"rule[{idx}] malformed extra"
            break
        raw_disabled = extra.get("disabled", False)
        if not isinstance(raw_disabled, bool):
            shadow_reason = f"rule[{idx}] malformed disabled"
            break
        if raw_disabled:
            continue
    raw_rtype = rule.get("type")
    raw_payload = rule.get("payload")
    raw_proxy = rule.get("proxy")
    if not isinstance(raw_rtype, str) or not isinstance(raw_payload, str) or not isinstance(raw_proxy, str):
        shadow_reason = f"rule[{idx}] malformed fields"
        break
    rtype = raw_rtype.upper().replace("-", "")
    payload = raw_payload.strip()
    proxy_name = raw_proxy.strip()
    if rtype in DOMAIN_ONLY_RULES:
        continue
    if rtype in ("IPCIDR", "IPCIDR6"):
        cidr = payload.split(",", 1)[0].strip()
        try:
            net = ipaddress.ip_network(cidr, strict=False)
        except ValueError:
            shadow_reason = f"rule[{idx}] unparseable {rtype} {payload!r}"
            break
        if target_addr in net:
            matched = (idx, rtype, cidr, proxy_name)
            break
        continue
    if rtype == "GEOIP" and payload.split(",", 1)[0].strip().upper() in ("LAN", "PRIVATE") and is_non_lan_ip:
        continue
    matched = (idx, rtype, payload, proxy_name)
    shadow_reason = f"shadowed/preempted by rule[{idx}] {rtype} {payload}".strip()
    break

def proxy_status(name):
    if not isinstance(name, str) or not name.strip():
        return "unknown"
    if name.upper() in ("DIRECT", "REJECT"):
        return "forbidden"
    info = proxies.get(name)
    if not isinstance(info, dict):
        return "unknown"
    raw_type = info.get("type")
    if not isinstance(raw_type, str):
        return "unknown"
    ptype = raw_type.strip().upper()
    if not ptype:
        return "unknown"
    if ptype in FORBIDDEN_PROXY_TYPES:
        return "forbidden"
    return "ok"

def resolve_chain(name):
    chain = []
    seen = set()
    cur = name
    for _ in range(10):
        if not isinstance(cur, str) or not cur:
            return chain, "empty proxy target"
        if cur in seen:
            return chain, f"proxy cycle at {cur}"
        seen.add(cur)
        info = proxies.get(cur)
        if not isinstance(info, dict):
            return chain, f"proxy {cur!r} missing from /proxies"
        raw_type = info.get("type")
        if not isinstance(raw_type, str) or not raw_type.strip():
            return chain, f"proxy {cur!r} has invalid type"
        ptype = raw_type.strip()
        chain.append((cur, ptype))
        if ptype.upper() in FORBIDDEN_PROXY_TYPES or cur.upper() in ("DIRECT", "REJECT"):
            return chain, f"resolves to forbidden proxy {cur} ({ptype})"
        if ptype.upper() in GROUP_PROXY_TYPES:
            raw_now = info.get("now")
            if not isinstance(raw_now, str) or not raw_now.strip():
                return chain, f"proxy group {cur} ({ptype}) has no active node"
            cur = raw_now.strip()
            continue
        return chain, None
    return chain, "proxy resolution exceeded max depth"

ok = True
reasons = []
if mode != "rule":
    ok = False
    reasons.append(f"mode={mode or 'unknown'} (expected rule)")

expected_entry = ""
rule_desc = "no matching rule"
if shadow_reason and not matched:
    ok = False
    reasons.append(shadow_reason)
elif not matched:
    ok = False
    reasons.append("no matching rule")
else:
    idx, rtype, payload, target_group = matched
    chain, resolve_err = resolve_chain(target_group)
    top_type = chain[0][1] if chain else ""
    if len(chain) > 1:
        resolved = f" ({top_type} -> {' -> '.join(n for n, _ in chain[1:])})"
    elif top_type:
        resolved = f" ({top_type})"
    else:
        resolved = ""
    rule_desc = f"rule[{idx}] {rtype} {payload} -> {target_group}{resolved}"
    if shadow_reason:
        ok = False
        reasons.append(shadow_reason)
    elif rtype != "IPCIDR" or payload != f"{vds_ip}/32":
        ok = False
        reasons.append(f"preempted by {rtype} {payload}")
    else:
        expected_entry = target_group
    if resolve_err:
        ok = False
        reasons.append(resolve_err)

vds_conns = []
malformed_conns = 0
for c in conns:
    if not isinstance(c, dict):
        malformed_conns += 1
        continue
    meta = c.get("metadata")
    if not isinstance(meta, dict):
        malformed_conns += 1
        continue
    if meta.get("destinationIP") == vds_ip or meta.get("host") == vds_ip:
        vds_conns.append(c)

if malformed_conns:
    ok = False
    reasons.append(f"{malformed_conns} malformed connection entry(s)")

if not vds_conns:
    conn_desc = "none (live chain unknown)"
else:
    chain_counts = Counter()
    forbidden_count = 0
    unknown_count = 0
    mismatch_count = 0
    for c in vds_conns:
        raw_chains = c.get("chains")
        if not isinstance(raw_chains, list) or not raw_chains or not all(isinstance(x, str) and x.strip() for x in raw_chains):
            ordered = []
        else:
            ordered = list(reversed(raw_chains))
        label = " -> ".join(ordered) if ordered else "unknown"
        chain_counts[label] += 1
        if not ordered:
            unknown_count += 1
        else:
            statuses = [proxy_status(x) for x in ordered]
            if "forbidden" in statuses:
                forbidden_count += 1
            elif "unknown" in statuses:
                unknown_count += 1
        if expected_entry and (not ordered or ordered[0] != expected_entry):
            mismatch_count += 1
    summary = ", ".join(f"{cnt}/{len(vds_conns)} via {lbl}" for lbl, cnt in chain_counts.most_common())
    conn_desc = f"{summary} ({forbidden_count} DIRECT/REJECT, {unknown_count} unknown)"
    if forbidden_count > 0:
        ok = False
        reasons.append(f"{forbidden_count} active forbidden connection(s)")
    if unknown_count > 0:
        ok = False
        reasons.append(f"{unknown_count} active connection(s) with unknown proxy")
    if mismatch_count > 0:
        ok = False
        reasons.append(f"{mismatch_count} connection(s) entry != {expected_entry}")

suffix = f" [FAIL: {'; '.join(reasons)}]" if reasons else ""
print(f"Host Clash first-hop ({vds_ip}): mode={mode or 'unknown'}, {rule_desc}{suffix}")
print(f"  active VDS connections: {conn_desc}")
sys.exit(0 if ok else 1)
PY
}

orca_status() {
  "$orca_cli" status --environment "$orca_env" --json 2>/dev/null | /usr/bin/python3 -I -c '
import json
import sys

try:
    response = json.load(sys.stdin)
    runtime = response["result"]["runtime"]
    state = runtime["state"]
    connection = runtime["connectionState"]
    healthy = response["ok"] and runtime["reachable"] and (state, connection) == ("ready", "connected")
except (ValueError, KeyError, TypeError):
    state = connection = "unavailable"
    healthy = False
print(f"{state} / {connection}")
sys.exit(0 if healthy else 1)
'
}

usage() {
  printf '%s\n' "Usage: $0 {status [--egress]|tunnel-stop|tunnel-start|vm-start|vm-stop|browser|browser-stop|schedule-status|schedule-gate [--quiet]|schedule-reconcile|override <duration|until-open> [--no-reconcile]|override-clear [--no-reconcile]}" >&2
  exit 64
}

schedule_agent_summary() {
  if launchctl print "$domain/$schedule_label" >/dev/null 2>&1; then
    printf '%s' 'loaded'
  else
    printf '%s' 'unloaded'
  fi
}

case "${1:-}" in
  status)
    [ "$#" -eq 1 ] || { [ "$#" -eq 2 ] && [ "$2" = --egress ]; } || usage
    rc=0
    sched_info=$(schedule_py status 2>/dev/null || printf 'unavailable')
    sched_agent=$(schedule_agent_summary)
    printf 'Schedule (%s): %s | agent=%s\n' "$egress_tz" "$sched_info" "$sched_agent"
    state=$(vm_state) || state=unavailable
    printf 'VM: %s\n' "${state:-unavailable}"
    printf '%s\n' 'VM LaunchAgent:'
    agent_status "$vm_label" || rc=1
    [ "$state" = Running ] || rc=1

    if /usr/bin/nc -z -G 2 -w 2 127.0.0.1 "$host_proxy_port" >/dev/null 2>&1; then
      printf 'Host Clash upstream (127.0.0.1:%s): reachable\n' "$host_proxy_port"
    else
      printf 'Host Clash upstream (127.0.0.1:%s): unreachable\n' "$host_proxy_port"
      rc=1
    fi

    printf 'Reverse tunnel (%s) LaunchAgent:\n' "$vm_tunnel_port"
    agent_status "$label" || rc=1
    if [ "$state" = Running ]; then
      if tunnel_listening; then
        printf '  VM 127.0.0.1:%s: listening\n' "$vm_tunnel_port"
      else
        case "$?" in
          1) printf '  VM 127.0.0.1:%s: not listening\n' "$vm_tunnel_port" ;;
          *) printf '  VM 127.0.0.1:%s: unavailable\n' "$vm_tunnel_port" ;;
        esac
        rc=1
      fi
      printf '%s\n' 'VM services:'
      vm_services_status || {
        [ "$?" -eq 1 ] || printf '%s\n' '  unavailable'
        rc=1
      }
    else
      printf '  VM 127.0.0.1:%s: unavailable\nVM services: unavailable\n' "$vm_tunnel_port"
    fi

    printf 'Orca paired runtime (%s): ' "$orca_env"
    orca_status || rc=1
    "$browser_script" --status || rc=1
    if [ "${2:-}" = --egress ]; then
      "$browser_script" --egress || rc=1
      clash_first_hop_status || rc=1
    fi
    exit "$rc"
    ;;
  tunnel-stop) tunnel_stop ;;
  tunnel-start) tunnel_start ;;
  browser)
    shift
    exec "$browser_script" "$@"
    ;;
  browser-stop)
    exec "$browser_script" --stop
    ;;
  vm-start)
    if ! schedule_gate_eval --quiet; then
      schedule_gate_eval >&2 || true
      exit 1
    fi
    state=$(vm_state)
    if [ "$state" != Running ]; then
      if ! launchctl print "$domain/$vm_label" >/dev/null 2>&1; then
        launchctl bootstrap "$domain" "$vm_plist"
      fi
      if ! agent_status "$vm_label" >/dev/null 2>&1; then
        launchctl kickstart "$domain/$vm_label"
      fi
    fi
    deadline=$(($(date +%s) + 60))
    until [ "$(vm_state)" = Running ] && [ -r "$ssh_config" ] && vm_ssh true >/dev/null 2>&1; do
      if [ "$(date +%s)" -ge "$deadline" ]; then
        printf 'Timed out waiting for %s VM SSH to become ready.\n' "$lima_instance" >&2
        exit 1
      fi
      sleep 1
    done

    tunnel_start
    deadline=$(($(date +%s) + 30))
    until agent_status "$label" >/dev/null && tunnel_listening >/dev/null 2>&1; do
      if [ "$(date +%s)" -ge "$deadline" ]; then
        printf 'Timed out waiting for the VM reverse tunnel on 127.0.0.1:%s.\n' "$vm_tunnel_port" >&2
        exit 1
      fi
      sleep 1
    done
    ;;
  vm-stop)
    rc=0
    # Always cut egress tunnel first (fail-closed even if Lima stop or vm_state fails).
    tunnel_stop || rc=1
    if ! state=$(vm_state); then
      state=unavailable
      rc=1
    fi
    if [ "$state" = Running ]; then
      LIMA_HOME="$lima_home" "$lima" stop "$lima_instance" || rc=1
    fi
    if launchctl print "$domain/$vm_label" >/dev/null 2>&1; then
      launchctl bootout "$domain/$vm_label" || rc=1
    fi
    exit "$rc"
    ;;
  schedule-status)
    sched_info=$(schedule_py status)
    sched_agent=$(schedule_agent_summary)
    printf 'Schedule (%s): %s | agent=%s\n' "$egress_tz" "$sched_info" "$sched_agent"
    ;;
  schedule-gate)
    shift
    schedule_gate_eval "$@"
    ;;
  schedule-reconcile)
    schedule_reconcile
    ;;
  _schedule-reconcile-locked)
    schedule_reconcile_unlocked
    ;;
  override)
    shift
    no_reconcile=0
    dur=""
    for arg in "$@"; do
      case "$arg" in
        --no-reconcile) no_reconcile=1 ;;
        *)
          [ -z "$dur" ] || usage
          dur="$arg"
          ;;
      esac
    done
    [ -n "$dur" ] || usage
    schedule_py set-override "$dur"
    if [ "$no_reconcile" -eq 0 ]; then
      schedule_reconcile --notify-busy
    fi
    ;;
  override-clear)
    shift
    no_reconcile=0
    for arg in "$@"; do
      case "$arg" in
        --no-reconcile) no_reconcile=1 ;;
        *) usage ;;
      esac
    done
    rm -f "$override_file"
    printf '%s\n' 'Override cleared.'
    if [ "$no_reconcile" -eq 0 ]; then
      schedule_reconcile --notify-busy
    fi
    ;;
  *) usage ;;
esac
