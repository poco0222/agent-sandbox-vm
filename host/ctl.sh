#!/bin/sh
set -eu
script_dir="$(cd -- "$(dirname -- "$0")" && pwd)"
state_dir="$script_dir"
status_format=text
ready_stage=
if [ "${1:-}" = ready ]; then
  case "$#:${2:-}" in
    1:|2:--json)
      shift
      exec /usr/bin/python3 -I "$script_dir/status-panel.py" --ready "$state_dir" "$@" 2>/dev/null
      ;;
    *) printf '%s\n' 'Usage: ctl.sh ready [--json]' >&2; exit 64 ;;
  esac
elif [ "${1:-}" = --ready-collect ]; then
  case "$#:${2:-}" in
    2:config|2:host|2:guest) ready_stage="$2"; status_format=records ;;
    *) exit 64 ;;
  esac
fi
if [ "${1:-}" = status ] && [ "${2:-}" = --json ]; then
  status_format=records
  state_dir="${SANDBOX_DIAGNOSTIC_STATE_DIR:-$script_dir}"
fi
env_file="$state_dir/env.sh"
if [ ! -f "$env_file" ]; then
  printf 'Missing required environment config: %s\n' "$env_file" >&2
  exit 1
fi
unset LANDING_IP FIRST_HOP_SHA256 ASVM_UDP_GROUP
case "$ready_stage" in
  config)
    unset ENV_NAME LIMA_BIN LIMA_HOME LIMA_INSTANCE SSH_HOST ORCA_ENV GUEST_USER GUEST_UID \
          HOST_PROXY_PORT VM_TUNNEL_PORT EGRESS_IP EGRESS_TZ
    . "$env_file" >&2
    ;;
  '') . "$env_file" ;;
esac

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
    ;;
esac
if [ -n "$ready_stage" ]; then
  : "${EGRESS_TZ:?EGRESS_TZ required in $env_file}"
fi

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
vds_ip="${LANDING_IP:-${EGRESS_IP:-}}"
export FIRST_HOP_SHA256 ASVM_UDP_GROUP HOST_PROXY_PORT
egress_tz="${EGRESS_TZ:-}"

label="local.$env_name.proxy-tunnel"
vm_label="local.$env_name.vm"
domain="gui/$(id -u)"
plist="$HOME/Library/LaunchAgents/$label.plist"
vm_plist="$HOME/Library/LaunchAgents/$vm_label.plist"
browser_script="$script_dir/open-claude-browser.sh"
tunnel_flag="$state_dir/.tunnel-enabled"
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

tunnel_probe='ports=$(ss -H -ltn "src 127.0.0.1 and sport = :$vm_tunnel_port") || exit 2; test -n "$ports"'
tunnel_listening() {
  vm_ssh "vm_tunnel_port='$vm_tunnel_port'; $tunnel_probe"
}

status_record() {
  printf 'check\t%s\t%s\t%s\t%s\n' "$1" "$2" "$3" "${4:-}"
}

agent_status() {
  if [ -n "${2:-}" ]; then
    if details=$(launchctl print "$domain/$1" 2>/dev/null); then
      printf '%s\n' "$details" | awk -v id="$2" '
        /^\tstate = / { state = substr($0, 10) }
        /^\tpid = [0-9]+$/ { pid = $3 }
        END {
          status = state == "running" ? "pass" : state == "" ? "unknown" : "fail"
          if (state !~ /^[a-z ]+$/) state = "unavailable"
          printf "check\t%s\t%s\t%s\t%s\n", id, status, state, pid
          exit status != "pass"
        }'
    else
      case "$?" in
        113) status_record "$2" fail unloaded ;;
        *) status_record "$2" unknown unavailable ;;
      esac
      return 1
    fi
    return
  fi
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
  (umask 077 && : >"$tunnel_flag")
  if ! launchctl print "$domain/$label" >/dev/null 2>&1; then
    launchctl bootstrap "$domain" "$plist"
  fi
  if ! agent_status "$label" >/dev/null 2>&1; then
    launchctl kickstart "$domain/$label" >/dev/null 2>&1 || true
  fi
}

vm_services_status() {
  safe_egress_tz=$(printf '%s' "$egress_tz" | tr -cd 'A-Za-z0-9_+/-')
  vm_ssh "guest_user='$guest_user' guest_uid='$guest_uid' vm_tunnel_port='$vm_tunnel_port' egress_tz='$safe_egress_tz' format='$status_format' stage='$ready_stage'; "'
    rc=0
    if [ "$stage" = guest ]; then
      if ('"$tunnel_probe"'); then
        printf "check\ttunnel_listener\tpass\tlistening\t\n"
      else
        case "$?" in
          1) printf "check\ttunnel_listener\tfail\tnot_listening\t\n" ;;
          *) printf "check\ttunnel_listener\tunknown\tunavailable\t\n" ;;
        esac
        rc=1
      fi
    fi
    service_state() {
      if [ "$format" = records ]; then
        case "$2" in
          active) result=pass ;;
          inactive|failed|activating|deactivating|reloading|maintenance) result=fail ;;
          *) result=unknown; set -- "$1" unavailable ;;
        esac
        printf "check\t%s\t%s\t%s\t\n" "$1" "$result" "${2:-unavailable}"
      else
        printf "  %s: %s\n" "$1" "${2:-unavailable}"
      fi
    }
    for unit in nftables.service systemd-networkd.service mihomo.service; do
      state=$(systemctl show -p ActiveState --value "$unit") || state=unavailable
      [ "$state" = active ] || rc=1
      service_state "$unit" "$state"
    done
    state=$(sudo -n -u "$guest_user" -H -- env "XDG_RUNTIME_DIR=/run/user/$guest_uid" systemctl --user show -p ActiveState --value orca-serve.service) || state=unavailable
    [ "$state" = active ] || rc=1
    service_state orca-serve.service "$state"
    sudo -n -u "$guest_user" -H -- /usr/bin/python3 -I - "$guest_user" "$format" <<'\''ORCA_PY'\'' || rc=1
import json, sqlite3, sys
guest_user, output = sys.argv[1:]

def report(state, value, text):
    print(f"check\torca_usage\t{state}\t{value}\t" if output == "records" else text)

try:
    conn = sqlite3.connect(f"file:/home/{guest_user}/.config/orca/profiles/local-default/profile-state.db?mode=ro", uri=True)
    row = conn.execute("SELECT payload FROM profile_state_documents WHERE domain=?", ("settings",)).fetchone()
    conn.close()
    if not row:
        report("fail", "missing", "  orca claudeOAuthUsageEnabled: missing [FAIL]")
        sys.exit(1)
    val = json.loads(row[0]).get("claudeOAuthUsageEnabled")
    if val is False:
        report("pass", "disabled", "  orca claudeOAuthUsageEnabled: false (verified)")
        sys.exit(0)
    report("fail", "unexpected", f"  orca claudeOAuthUsageEnabled: {val!r} [FAIL: expected false]")
    sys.exit(1)
except Exception as err:
    report("unknown", "unavailable", f"  orca claudeOAuthUsageEnabled: unavailable ({err})")
    sys.exit(1)
ORCA_PY
    /usr/bin/python3 -I - "$vm_tunnel_port" "$format" <<'\''PY'\'' || rc=1
import pwd
import re
import subprocess
import sys
from pathlib import Path

tunnel_port, output = sys.argv[1:]

def report(state, value, text):
    if output == "records":
        print(f"check\tfirewall\t{state}\t{value}\t")
    else:
        print(f"  nftables kernel rules (inet claude_egress): {text}")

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
        report("unknown", "missing_or_unavailable", "missing or unavailable")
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
        report("fail", "missing_rules", "mismatch (missing required rules)")
        sys.exit(1)
    if live != conf:
        report("fail", "differs", "mismatch (differs from /etc/nftables.conf)")
        sys.exit(1)
    report("pass", "verified", "verified (policy drop, matches /etc/nftables.conf)")
except Exception:
    report("unknown", "unavailable", "unavailable")
    sys.exit(1)
PY
    if [ "$format" = records ]; then
      /usr/bin/python3 -I - "$guest_user" "$guest_uid" "$egress_tz" "$stage" <<'\''ISOLATION_PY'\'' || rc=1
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import time
from zoneinfo import ZoneInfo

guest_user, _guest_uid, egress_tz, *stage = sys.argv[1:]
ready = stage == ["guest"]
now_ts = time.time()
now_dt = datetime.fromtimestamp(now_ts, timezone.utc)

FONTS_SC = (
    "Microsoft YaHei", "Microsoft YaHei UI", "SimSun", "NSimSun", "SimHei",
    "KaiTi", "FangSong", "DengXian", "PingFang SC", "Hiragino Sans GB",
    "STHeiti", "STSong", "Songti SC", "Source Han Sans CN", "Source Han Sans SC",
    "Noto Sans CJK SC", "Noto Serif CJK SC", "WenQuanYi Micro Hei", "WenQuanYi Zen Hei",
)
FONTS_TC = (
    "Microsoft JhengHei", "PMingLiU", "MingLiU", "DFKai-SB",
    "PingFang TC", "PingFang HK", "Source Han Sans TW", "Noto Sans CJK TC",
)
FONTS_CN_VENDOR = (
    "MiSans", "MIUI", "HarmonyOS Sans SC", "HarmonyOS Sans", "HONOR Sans",
    "OPPO Sans", "vivo Sans", "Alibaba PuHuiTi", "Alibaba Sans", "DingTalk JinBuTi",
    "Douyin Sans", "HYQiHei", "FZShuSong-Z01S", "FZKai-Z03S", "FZHei-B01S", "FZFangSong-Z02S",
)

def emit(key, payload):
    print(f"extra\t{key}\t" + json.dumps(payload, separators=(",", ":")))

def norm_loc(name):
    base, at, mod = name.strip().partition("@")
    lang_part, dot, codeset = base.partition(".")
    if not dot:
        return name.strip()
    codeset = "".join(c for c in codeset.lower() if c.isalnum())
    if codeset.isdigit():
        codeset = "iso" + codeset
    return lang_part + "." + codeset + at + mod

def fmt_offset(sec):
    if sec is None:
        return None
    sign = "+" if sec >= 0 else "-"
    mins = abs(sec) // 60
    return f"{sign}{mins // 60:02d}:{mins % 60:02d}"

def zone_canon(name):
    if not name:
        return ""
    try:
        resolved = os.path.realpath(str(Path("/usr/share/zoneinfo") / name.lstrip("/")))
        marker = "/usr/share/zoneinfo/"
        if marker in resolved:
            return resolved.split(marker, 1)[1]
    except OSError:
        pass
    return name

def same_zone(a, b):
    return bool(a and b and (a == b or zone_canon(a) == zone_canon(b)))

REVIEWER_PY = r"""
import json, locale, os, re, shlex, subprocess, sys
import stat
from collections import deque
from datetime import datetime, timezone
from pathlib import Path

now_ts = float(sys.argv[1])
guest_user = sys.argv[2]
ready = sys.argv[3:] == ["guest"]
now_dt = datetime.fromtimestamp(now_ts, timezone.utc)

out = {
    "tz": os.environ.get("TZ", ""),
    "lang": os.environ.get("LANG", ""),
    "lc_all": os.environ.get("LC_ALL", ""),
    "reviewer_offset_sec": None,
    "browser_script_tz": "",
    "locale_generated": None,
    "locale_loadable": None,
    "env_query_ok": True,
    "anthropic_base_url_present": False,
    "proxy_vars_present": [],
}
try:
    off = now_dt.astimezone().utcoffset()
    if off is not None:
        out["reviewer_offset_sec"] = int(off.total_seconds())
except Exception:
    pass

script_path = Path(f"/home/{guest_user}/.local/bin/claude-browser-session.sh")
try:
    if script_path.is_file():
        for line in script_path.read_text(encoding="utf-8", errors="replace").splitlines():
            stripped = line.strip()
            if not stripped or stripped.startswith("#"):
                continue
            m = re.search(r"\bTZ=([A-Za-z0-9_+/-]+)", stripped)
            if m:
                out["browser_script_tz"] = m.group(1)
                break
except OSError:
    pass

target_loc = "en_US.UTF-8"

def norm_loc(name):
    base, at, mod = name.strip().partition("@")
    lang_part, dot, codeset = base.partition(".")
    if not dot:
        return name.strip()
    codeset = "".join(c for c in codeset.lower() if c.isalnum())
    if codeset.isdigit():
        codeset = "iso" + codeset
    return lang_part + "." + codeset + at + mod

try:
    loc_proc = subprocess.run(["locale", "-a"], capture_output=True, text=True, timeout=5, check=True)
    want = norm_loc(target_loc)
    out["locale_generated"] = any(norm_loc(item) == want for item in loc_proc.stdout.split())
except Exception:
    out["locale_generated"] = None

prev_loc = None
try:
    prev_loc = locale.setlocale(locale.LC_ALL)
    locale.setlocale(locale.LC_ALL, target_loc)
    out["locale_loadable"] = True
except Exception:
    out["locale_loadable"] = False
finally:
    if prev_loc is not None:
        try:
            locale.setlocale(locale.LC_ALL, prev_loc)
        except Exception:
            pass

watch_proxy = ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "http_proxy", "https_proxy", "all_proxy")
watch_all = {"ANTHROPIC_BASE_URL", *watch_proxy}
found_names = set(os.environ.keys()) & watch_all

def executable_candidate(candidate):
    # Resolve links one component at a time so even an alias cannot enter Claude config.
    resolved = Path("/")
    parts = deque(candidate.parts[1:])
    links = 0
    while parts:
        part = parts.popleft()
        if part == "..":
            resolved = resolved.parent
            continue
        if (part.lower() in {".claude", ".claude.json", ".credentials.json"}
                or (resolved.name == ".config" and part.lower() == "claude")):
            raise PermissionError
        path = resolved / part
        mode = path.lstat().st_mode
        if stat.S_ISLNK(mode):
            links += 1
            if links > 40:
                return False
            target = path.readlink()
            if target.is_absolute():
                resolved = Path("/")
                target_parts = target.parts[1:]
            else:
                target_parts = target.parts
            parts.extendleft(reversed(target_parts))
        elif not parts:
            return stat.S_ISREG(mode) and os.access(path, os.X_OK)
        elif not stat.S_ISDIR(mode):
            return False
        else:
            resolved = path
    return False

def claude_binary_status(runtime_path):
    for directory in runtime_path.split(os.pathsep):
        candidate = Path(directory) / "claude"
        if not candidate.is_absolute():
            return "unknown"
        try:
            if executable_candidate(candidate):
                return "pass"
        except (FileNotFoundError, NotADirectoryError):
            continue
        except OSError:
            return "unknown"
    return "fail"

systemd_env = {**os.environ, "XDG_RUNTIME_DIR": f"/run/user/{os.getuid()}"}
runtime_path = "/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin"
try:
    p1 = subprocess.run(["systemctl", "--user", "show-environment"], capture_output=True, text=True, timeout=5, env=systemd_env)
    if p1.returncode != 0:
        out["env_query_ok"] = False
    else:
        for line in p1.stdout.splitlines():
            if "=" in line:
                k, v = line.split("=", 1)
                k = k.strip()
                if k in watch_all:
                    found_names.add(k)
                elif ready and k == "PATH":
                    values = shlex.split(v)
                    if len(values) != 1:
                        raise ValueError
                    runtime_path = values[0]
except Exception:
    out["env_query_ok"] = False

try:
    p2 = subprocess.run(
        ["systemctl", "--user", "show", "-p", "Environment", "--value", "orca-serve.service"],
        capture_output=True, text=True, timeout=5, env=systemd_env,
    )
    if p2.returncode != 0:
        out["env_query_ok"] = False
    else:
        raw = p2.stdout.strip()
        if raw:
            for tok in shlex.split(raw):
                if "=" in tok:
                    k, v = tok.split("=", 1)
                    k = k.strip()
                    if k in watch_all:
                        found_names.add(k)
                    elif ready and k == "PATH":
                        runtime_path = v
except Exception:
    out["env_query_ok"] = False

out["anthropic_base_url_present"] = "ANTHROPIC_BASE_URL" in found_names
out["proxy_vars_present"] = sorted(n for n in found_names if n in watch_proxy)
if ready:
    out["claude_binary"] = claude_binary_status(runtime_path) if out["env_query_ok"] else "unknown"
print("REVIEWER_JSON:" + json.dumps(out, separators=(",", ":")))
"""

rev = {}
rev_ok = False
try:
    reviewer_cmd = ["/usr/bin/python3", "-I", "-", str(now_ts), guest_user, *stage]
    if not ready:
        reviewer_cmd = ["/bin/bash", "-lc", "exec /usr/bin/python3 -I - \"$1\" \"$2\"",
                        "_", str(now_ts), guest_user]
    rp = subprocess.run(
        ["sudo", "-n", "-u", guest_user, "-H", "--", *reviewer_cmd],
        input=REVIEWER_PY, capture_output=True, text=True, timeout=10,
    )
    if rp.returncode == 0:
        for ln in reversed(rp.stdout.splitlines()):
            if ln.startswith("REVIEWER_JSON:"):
                rev = json.loads(ln[len("REVIEWER_JSON:"):])
                rev_ok = isinstance(rev, dict)
                break
except Exception:
    rev_ok = False

# 1. guest_tz
localtime_target = ""
try:
    localtime_target = os.readlink("/etc/localtime")
except OSError:
    pass
link_zone = localtime_target.split("zoneinfo/", 1)[1] if "zoneinfo/" in localtime_target else ""
sys_tz_file = ""
try:
    sys_tz_file = Path("/etc/timezone").read_text(encoding="utf-8", errors="replace").strip()
except OSError:
    pass
system_tz = sys_tz_file or link_zone

sys_off_sec = None
try:
    with open("/etc/localtime", "rb") as fh:
        sys_zone = ZoneInfo.from_file(fh)
    off = now_dt.astimezone(sys_zone).utcoffset()
    if off is not None:
        sys_off_sec = int(off.total_seconds())
except Exception:
    pass

exp_off_sec = None
if egress_tz:
    try:
        off = now_dt.astimezone(ZoneInfo(egress_tz)).utcoffset()
        if off is not None:
            exp_off_sec = int(off.total_seconds())
    except Exception:
        pass

reviewer_tz = rev.get("tz", "") if rev_ok else ""
rev_off_sec = rev.get("reviewer_offset_sec") if rev_ok else None
browser_script_tz = rev.get("browser_script_tz", "") if rev_ok else ""

if not egress_tz or exp_off_sec is None or sys_off_sec is None or not rev_ok or rev_off_sec is None:
    tz_status, tz_value = "unknown", "unavailable"
else:
    sys_ok = (sys_off_sec == exp_off_sec) and (not sys_tz_file or same_zone(sys_tz_file, egress_tz)) and (not link_zone or same_zone(link_zone, egress_tz))
    rev_tz_ok = rev_off_sec == exp_off_sec
    if reviewer_tz:
        try:
            r_off = now_dt.astimezone(ZoneInfo(reviewer_tz)).utcoffset()
            rev_tz_ok = rev_tz_ok and (r_off is not None and int(r_off.total_seconds()) == exp_off_sec) and same_zone(reviewer_tz, egress_tz)
        except Exception:
            rev_tz_ok = False
    if not sys_ok or not rev_tz_ok:
        tz_status, tz_value = "fail", "mismatch"
    elif not browser_script_tz:
        tz_status, tz_value = "unknown", "browser_script_unavailable"
    else:
        try:
            b_off = now_dt.astimezone(ZoneInfo(browser_script_tz)).utcoffset()
            bs_ok = (b_off is not None and int(b_off.total_seconds()) == exp_off_sec) and same_zone(browser_script_tz, egress_tz)
        except Exception:
            bs_ok = False
        tz_status, tz_value = ("pass", "matched") if bs_ok else ("fail", "mismatch")

emit("guest_tz", {
    "status": tz_status,
    "value": tz_value,
    "expected_tz": egress_tz,
    "system_tz": system_tz,
    "localtime_target": localtime_target,
    "reviewer_tz": reviewer_tz,
    "browser_script_tz": browser_script_tz,
    "expected_offset": fmt_offset(exp_off_sec),
    "system_offset": fmt_offset(sys_off_sec),
    "reviewer_offset": fmt_offset(rev_off_sec),
})

# 2. guest_locale
lang = rev.get("lang", "") if rev_ok else ""
lc_all = rev.get("lc_all", "") if rev_ok else ""
loc_gen = rev.get("locale_generated") if rev_ok else None
loc_load = rev.get("locale_loadable") if rev_ok else None
eff_loc = lc_all or lang
want_loc = norm_loc("en_US.UTF-8")
if not rev_ok or loc_gen is None or loc_load is None:
    loc_status, loc_value = "unknown", "unavailable"
elif lang.lower().startswith("zh") or lc_all.lower().startswith("zh"):
    loc_status, loc_value = "fail", "zh_locale"
elif not eff_loc:
    loc_status, loc_value = "fail", "missing"
elif norm_loc(lang) != want_loc or (lc_all and norm_loc(lc_all) != want_loc):
    loc_status, loc_value = "fail", "unexpected"
elif not loc_gen:
    loc_status, loc_value = "fail", "not_generated"
elif not loc_load:
    loc_status, loc_value = "fail", "not_loadable"
else:
    loc_status, loc_value = "pass", "en_US.UTF-8"

emit("guest_locale", {
    "status": loc_status,
    "value": loc_value,
    "lang": lang,
    "lc_all": lc_all,
    "generated": loc_gen,
    "loadable": loc_load,
})

# 3. dns_isolation
nameservers = []
resolv_readable = True
try:
    for line in Path("/etc/resolv.conf").read_text(encoding="utf-8", errors="replace").splitlines():
        fields = line.split("#", 1)[0].split()
        if len(fields) >= 2 and fields[0] == "nameserver":
            nameservers.append(fields[1].split("%")[0])
except OSError:
    resolv_readable = False

resolved_state = "unavailable"
resolved_query_ok = False
load_state = active_state = ""
try:
    rp2 = subprocess.run(
        ["systemctl", "show", "-p", "LoadState", "-p", "ActiveState", "systemd-resolved.service"],
        capture_output=True, text=True, timeout=5,
    )
    if rp2.returncode == 0:
        props = {}
        for ln in rp2.stdout.splitlines():
            if "=" in ln:
                k, v = ln.split("=", 1)
                props[k.strip()] = v.strip()
        if "LoadState" in props and "ActiveState" in props:
            load_state, active_state = props["LoadState"], props["ActiveState"]
            resolved_state = f"{load_state}/{active_state}"
            resolved_query_ok = True
except Exception:
    pass

if not resolv_readable or not resolved_query_ok:
    dns_status, dns_value = "unknown", "unavailable"
else:
    confined = bool(nameservers) and all(ns == "127.0.0.1" for ns in nameservers)
    res_ok = (load_state in ("masked", "not-found")) and (active_state not in ("active", "activating", "reloading"))
    if confined and res_ok:
        dns_status, dns_value = "pass", "confined"
    else:
        dns_status, dns_value = "fail", "unconfined" if not confined else "resolved_active"

emit("dns_isolation", {
    "status": dns_status,
    "value": dns_value,
    "nameservers": nameservers[:16],
    "resolved_state": resolved_state,
})

# 4. ipv6_isolation
sysctl_disabled = None
try:
    vals = [Path(f"/proc/sys/net/ipv6/conf/{iface}/disable_ipv6").read_text(encoding="utf-8").strip() for iface in ("all", "default", "lo")]
    sysctl_disabled = all(v == "1" for v in vals)
except OSError:
    sysctl_disabled = None

global_addrs = None
try:
    ap = subprocess.run(["ip", "-6", "-j", "addr", "show", "scope", "global"], capture_output=True, text=True, timeout=3, check=True)
    global_addrs = sum(len(link.get("addr_info", [])) for link in json.loads(ap.stdout))
except Exception:
    global_addrs = None

default_routes = None
try:
    rp3 = subprocess.run(["ip", "-6", "-j", "route", "show", "default"], capture_output=True, text=True, timeout=3, check=True)
    default_routes = len(json.loads(rp3.stdout))
except Exception:
    default_routes = None

if sysctl_disabled is None or global_addrs is None or default_routes is None:
    ipv6_status, ipv6_value = "unknown", "unavailable"
elif sysctl_disabled is True and global_addrs == 0 and default_routes == 0:
    ipv6_status, ipv6_value = "pass", "disabled"
else:
    ipv6_status, ipv6_value = "fail", "enabled"

emit("ipv6_isolation", {
    "status": ipv6_status,
    "value": ipv6_value,
    "sysctl_disabled": sysctl_disabled,
    "global_addrs": global_addrs,
    "default_routes": default_routes,
})

# 5. systemd_hardening
nft_persist = None
try:
    pconf = Path("/etc/systemd/system/nftables.service.d/persist.conf")
    pconf_ok = pconf.is_file() and any(ln.strip() == "ExecStop=" for ln in pconf.read_text(encoding="utf-8", errors="replace").splitlines())
    np = subprocess.run(["systemctl", "show", "-p", "ExecStop", "--value", "nftables.service"], capture_output=True, text=True, timeout=5)
    if np.returncode == 0:
        nft_persist = pconf_ok and (np.stdout.strip() == "")
except Exception:
    nft_persist = None

net_req_nft = None
try:
    rconf = Path("/etc/systemd/system/systemd-networkd.service.d/require-nftables.conf")
    rconf_ok = rconf.is_file()
    mp = subprocess.run(["systemctl", "show", "-p", "Requires", "-p", "After", "systemd-networkd.service"], capture_output=True, text=True, timeout=5)
    if mp.returncode == 0:
        props = {}
        for ln in mp.stdout.splitlines():
            if "=" in ln:
                k, v = ln.split("=", 1)
                props[k.strip()] = set(v.split())
        reqs = props.get("Requires", set())
        afters = props.get("After", set())
        net_req_nft = rconf_ok and ("nftables.service" in reqs) and ("nftables.service" in afters)
except Exception:
    net_req_nft = None

if nft_persist is None or net_req_nft is None:
    sysd_status, sysd_value = "unknown", "unavailable"
elif nft_persist and net_req_nft:
    sysd_status, sysd_value = "pass", "hardened"
else:
    sysd_status, sysd_value = "fail", "unhardened"

emit("systemd_hardening", {
    "status": sysd_status,
    "value": sysd_value,
    "nftables_persist": nft_persist,
    "networkd_requires_nftables": net_req_nft,
})

# 6. claude_env_hygiene (names ONLY)
base_present = bool(rev.get("anthropic_base_url_present")) if rev_ok else False
proxy_present = list(rev.get("proxy_vars_present", [])) if rev_ok else []
if not rev_ok or not rev.get("env_query_ok"):
    env_status, env_value = "unknown", "unavailable"
elif base_present:
    env_status, env_value = "fail", "anthropic_base_url_set"
elif proxy_present:
    env_status, env_value = "fail", "proxy_env_present"
else:
    env_status, env_value = "pass", "clean"

emit("claude_env_hygiene", {
    "status": env_status,
    "value": env_value,
    "anthropic_base_url_present": base_present,
    "proxy_vars_present": proxy_present,
})

# 7. guest_mounts (virtiofs from /proc/mounts)
def unescape_mount(s):
    return re.sub(r"\\([0-7]{3})", lambda m: chr(int(m.group(1), 8)), s)

guest_mounts = []
mounts_readable = False
try:
    for line in Path("/proc/mounts").read_text(encoding="utf-8", errors="replace").splitlines():
        parts = line.split()
        if len(parts) >= 4 and parts[2] == "virtiofs":
            opts = parts[3].split(",")
            guest_mounts.append({"mountpoint": unescape_mount(parts[1]), "rw": "rw" in opts})
    mounts_readable = True
except OSError:
    mounts_readable = False

emit("guest_mounts", {"readable": mounts_readable, "mounts": guest_mounts})

if ready:
    emit("claude_binary", {"status": rev.get("claude_binary", "unknown") if rev_ok else "unknown"})
    sys.exit(0)

# 8. guest_fonts (fc-list : family, always info or unknown)
sc_hits, tc_hits, vendor_hits = [], [], []
fonts_ok = False
try:
    fp = subprocess.run(["fc-list", ":", "family"], capture_output=True, text=True, timeout=5)
    if fp.returncode == 0:
        families = set()
        for line in fp.stdout.splitlines():
            for part in line.split(","):
                cleaned = part.strip().lower()
                if cleaned:
                    families.add(cleaned)
        sc_hits = [f for f in FONTS_SC if f.lower() in families][:12]
        tc_hits = [f for f in FONTS_TC if f.lower() in families][:12]
        vendor_hits = [f for f in FONTS_CN_VENDOR if f.lower() in families][:12]
        fonts_ok = True
except Exception:
    fonts_ok = False

if not fonts_ok:
    fonts_status, fonts_value = "unknown", "unavailable"
elif sc_hits or tc_hits or vendor_hits:
    fonts_status, fonts_value = "info", f"sc={len(sc_hits)},tc={len(tc_hits)},vendor={len(vendor_hits)}"
else:
    fonts_status, fonts_value = "info", "none"

emit("guest_fonts", {
    "status": fonts_status,
    "value": fonts_value,
    "sc_hits": sc_hits,
    "tc_hits": tc_hits,
    "vendor_hits": vendor_hits,
})
ISOLATION_PY
    fi
    exit "$rc"
  '
}

clash_first_hop_status() {
  /usr/bin/python3 -I - "$vds_ip" "$status_format" <<'PY'
from collections import Counter
from hashlib import sha256
import http.client
import ipaddress
import json
import os
from pathlib import Path
import re
import socket
import stat
import subprocess
import sys

vds_ip = sys.argv[1]
records = sys.argv[2:] == ["records"]

def unavailable(code, text):
    if records:
        print("clash\t" + json.dumps({"clash_rules": {"status": "unknown", "value": code}}))
    else:
        print(f"Host Clash first-hop ({vds_ip}): unavailable ({text})")
    sys.exit(1)

try:
    target_addr = ipaddress.ip_address(vds_ip)
except ValueError:
    vds_ip = "unknown"
    unavailable("invalid_landing_ip", "invalid landing address")
udp_group = os.environ.get("ASVM_UDP_GROUP")
expected_hop = os.environ.get("FIRST_HOP_SHA256")
if expected_hop is not None and re.fullmatch(r"[0-9a-f]{64}", expected_hop) is None:
    unavailable("invalid_route", "invalid first-hop node binding")
cfg_path = Path.home().resolve() / "Library/Application Support/io.github.clash-verge-rev.clash-verge-rev/clash-verge.yaml"

def controller_config():
    # Deployed ctl.sh runs without vmsetup. Use the same system YAML parser, including JSON-form configs.
    if cfg_path.resolve() != cfg_path:
        raise ValueError
    try:
        fd = os.open(cfg_path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except FileNotFoundError:
        return {}
    with os.fdopen(fd, "rb") as file:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_nlink != 1:
            raise ValueError
        limit = 8 * 1024 * 1024
        raw = file.read(limit + 1)
        if len(raw) > limit:
            raise ValueError
    parser = r"""
source = STDIN.read
begin
  abort if Psych.parse_stream(source).children.size > 1
rescue Psych::SyntaxError => error
  # Match the macOS Psych flow URL workaround in native/network_merge.rb.
  raise unless error.problem == "found unexpected ':'"
  lines = source.lines
  line = lines.fetch(error.line - 1)
  start = error.column - 1
  url = line[start..-1][/\A[a-z][a-z0-9+.-]*:\/\/[^\s,\[\]{}]+/i]
  raise unless url
  line[start, url.length] = "'#{url.gsub("'", "''")}'"
  source = lines.join
  retry
end
config = YAML.safe_load(source, permitted_classes: [Date, Time, Symbol], aliases: true)
abort unless config.is_a?(Hash)
group, port, target, first = ARGV
unless group.empty?
  require 'digest'
  listener = {'name'=>group+'-in','type'=>'mixed','port'=>Integer(port),'listen'=>'127.0.0.1','proxy'=>group}
  abort unless Array(config['listeners']).select { |row| row['name'] == listener['name'] } == [listener]
  matches = Array(config['proxies']).select { |row| row['name'] == group+'-exit' }
  abort unless matches.size == 1 && %w[wireguard hysteria2].include?(matches.first['type']) &&
    matches.first['server'] == target && Digest::SHA256.hexdigest(matches.first.fetch('dialer-proxy')) == first
end
print JSON.generate(config.slice("external-controller-unix", "secret"))
"""
    result = subprocess.run(["/usr/bin/ruby", "-ryaml", "-rdate", "-rjson", "-e", parser,
                             udp_group or "", os.environ.get("HOST_PROXY_PORT", ""), vds_ip, expected_hop or ""],
                            input=raw, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, check=True, timeout=5,
                            env={"HOME": "/", "PATH": "/usr/bin:/bin", "LANG": "en_US.UTF-8"})
    return json.loads(result.stdout)

def service_placeholder(path):
    # Verge service mode leaves only this exact macOS per-user placeholder absent. Ignore TMPDIR.
    if path.name != "verge-mihomo.sock":
        return False
    temp = Path(subprocess.check_output(["/usr/bin/getconf", "DARWIN_USER_TEMP_DIR"], text=True, timeout=2,
                                       stderr=subprocess.DEVNULL, env={"PATH": "/usr/bin:/bin"}).strip())
    if not temp.is_absolute() or path.parent not in (temp, temp.resolve()):
        return False
    info = temp.lstat()
    return stat.S_ISDIR(info.st_mode) and info.st_uid == os.getuid() and not info.st_mode & 0o077


try:
    config = controller_config()
    secret = config.get("secret") or ""
    if not isinstance(secret, str) or len(secret) > 4096 or not secret.isascii() or (secret and not secret.isprintable()):
        raise ValueError
    default = f"/var/run/clash-verge-service/users/{os.getuid()}/verge-mihomo.sock"
    sock_path = config.get("external-controller-unix", default)
    if (not isinstance(sock_path, str) or re.search(r"[\x00-\x1f\x7f]", sock_path)
            or not Path(sock_path).is_absolute() or ".." in Path(sock_path).parts):
        raise ValueError
    sock_path = Path(sock_path)
    try:
        socket_info = sock_path.lstat()
    except FileNotFoundError:
        if sock_path == Path(default) or not service_placeholder(sock_path):
            raise
        sock_path = Path(default)
        socket_info = sock_path.lstat()
    if not stat.S_ISSOCK(socket_info.st_mode) or socket_info.st_uid not in (0, os.getuid()) or socket_info.st_nlink != 1:
        raise ValueError
    for parent in sock_path.parents:
        entry = parent.lstat()
        if entry.st_uid not in (0, os.getuid()) or (stat.S_ISLNK(entry.st_mode) and entry.st_uid != 0):
            raise ValueError
except (OSError, RuntimeError, ValueError, subprocess.SubprocessError):
    unavailable("no_socket", "control socket or configuration unavailable")

class UnixHTTP(http.client.HTTPConnection):
    def __init__(self, path):
        super().__init__("localhost", timeout=3)
        self._path = path
    def connect(self):
        s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        s.settimeout(self.timeout)
        try:
            s.connect(os.fspath(self._path))
            if not os.path.samestat(socket_info, self._path.lstat()):
                raise OSError
        except OSError:
            s.close()
            raise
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
        or "connections" not in conns_resp
        or not (isinstance(conns_resp["connections"], list)
                or (expected_hop is not None and conns_resp["connections"] is None))
    ):
        raise RuntimeError("malformed Clash API response")
    raw_mode = cfg_resp.get("mode")
    if not isinstance(raw_mode, str):
        raise RuntimeError("malformed Clash mode")
    mode = raw_mode.strip().lower()
    rules = rules_resp["rules"]
    proxies = proxies_resp["proxies"]
    conns = conns_resp["connections"] or []
except Exception:
    unavailable("controller_unavailable", "control request failed")

DOMAIN_ONLY_RULES = {
    "DOMAIN", "DOMAINSUFFIX", "DOMAINKEYWORD",
    "DOMAINREGEX", "DOMAINWILDCARD", "GEOSITE",
}
FORBIDDEN_PROXY_TYPES = {"DIRECT", "REJECT", "REJECTDROP", "COMPATIBLE", "PASS"}
GROUP_PROXY_TYPES = {"SELECTOR", "URLTEST", "FALLBACK", "LOADBALANCE", "RELAY"}
CONCRETE_PROXY_TYPES = {
    "SHADOWSOCKS", "SHADOWSOCKSR", "VMESS", "VLESS", "TROJAN", "HYSTERIA", "HYSTERIA2",
    "TUIC", "SOCKS5", "HTTP", "SNELL", "SSH", "MIERU", "ANYTLS", "WIREGUARD",
}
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

def matches_binding(name, proxy_type):
    return (proxy_type.strip().upper().replace("-", "") in CONCRETE_PROXY_TYPES
            and sha256(name.encode("utf-8", errors="surrogatepass")).hexdigest() == expected_hop)

ok = True
reasons = []
if mode != "rule":
    ok = False
    reasons.append(f"mode={mode or 'unknown'} (expected rule)")

expected_entry = ""
rule_desc = "no matching rule"
chain = []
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
    elif expected_hop is not None and not matches_binding(*chain[-1]):
        ok = False
        reasons.append("Clash first-hop rule differs from the bound node")

if udp_group:
    group = proxies.get(udp_group)
    if (not isinstance(group, dict) or group.get("type") != "Selector" or group.get("now") != udp_group + "-exit"
            or group.get("all") != [udp_group + "-exit"]):
        ok = False
        reasons.append("Dedicated UDP route differs from the bound group")

rules_ok = ok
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

chain_counts = Counter()
forbidden_count = unknown_count = mismatch_count = binding_mismatch = 0
if not vds_conns:
    conn_desc = "none (live chain unknown)"
else:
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
            elif expected_hop is not None and not matches_binding(ordered[-1], proxies[ordered[-1]]["type"]):
                binding_mismatch += 1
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
    if binding_mismatch > 0:
        ok = False
        reasons.append(f"{binding_mismatch} connection(s) differ from the bound first-hop node")

if records:
    def fingerprint(value):
        return sha256(json.dumps(value, sort_keys=True).encode()).hexdigest()

    def display_label(value):
        if any(marker in value for marker in ("://", "Bearer ", "?", "\\")):
            return "[…]"
        return "".join(char for char in value if char.isprintable())[:90]

    live_status = "not_run"
    if forbidden_count or mismatch_count or binding_mismatch:
        live_status = "fail"
    elif malformed_conns or unknown_count:
        live_status = "unknown"
    elif vds_conns:
        live_status = "pass"
    if mode != "rule":
        rule_result = "wrong_mode"
    elif not matched:
        rule_result = "no_match" if not shadow_reason else "invalid_rules"
    elif shadow_reason or not expected_entry:
        rule_result = "preempted"
    else:
        rule_result = "matched" if rules_ok else "invalid_route"
    print("clash\t" + json.dumps({
        "clash_rules": {
            "status": "pass" if rules_ok else "fail",
            "value": rule_result,
            "mode": mode if mode in ("rule", "global", "direct", "script") else "unknown",
            "position": matched[0] + 1 if matched else None,
            "route": [display_label(name) for name, _ in chain],
            "fingerprint": fingerprint([vds_ip, mode, matched, chain]),
        },
        "clash_connections": {
            "status": live_status,
            "value": len(vds_conns),
            "routes": [{"route": display_label(route), "count": count}
                       for route, count in chain_counts.most_common(8)],
            "fingerprint": fingerprint(sorted(chain_counts)) if vds_conns else None,
        },
    }))
else:
    suffix = f" [FAIL: {'; '.join(reasons)}]" if reasons else ""
    print(f"Host Clash first-hop ({vds_ip}): mode={mode or 'unknown'}, {rule_desc}{suffix}")
    print(f"  active VDS connections: {conn_desc}")
sys.exit(0 if ok else 1)
PY
}

orca_status() {
  /usr/bin/python3 -I -c '
import json
import subprocess
import sys

format, command, environment = sys.argv[1:]
try:
    result = subprocess.run([command, "status", "--environment", environment, "--json"],
                            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                            timeout=5 if format == "records" else None)
    response = json.loads(result.stdout)
    error = response.get("error") if isinstance(response, dict) else None
    missing = (f"Unknown Orca server in --environment {environment}: "
               f"no paired Orca server is named or has id {environment}.")
    if (result.returncode > 0 and isinstance(error, dict) and response.get("ok") is False
            and response.get("result") is None and error.get("code") == "invalid_argument"
            and error.get("message") == missing):
        print("check\torca\tfail\tunpaired\t" if format == "records" else "unpaired")
        sys.exit(1)
    runtime = response["result"]["runtime"]
    state = runtime["state"]
    connection = runtime["connectionState"]
    healthy = (result.returncode == 0 and response["ok"] is True and runtime["reachable"] is True
               and (state, connection) == ("ready", "connected"))
except (OSError, subprocess.TimeoutExpired, ValueError, KeyError, TypeError):
    state = connection = "unavailable"
    healthy = False
if format == "records":
    if not all(isinstance(value, str) and value.isascii() and value.replace("-", "").replace("_", "").isalpha()
               for value in (state, connection)):
        state = connection = "unavailable"
        healthy = False
    verdict = "pass" if healthy else "unknown" if state == "unavailable" else "fail"
    print(f"check\torca\t{verdict}\t{state} / {connection}\t")
else:
    print(f"{state} / {connection}")
sys.exit(0 if healthy else 1)
' "$status_format" "$orca_cli" "$orca_env"
}

status_line() {
  if [ "$status_format" = records ]; then
    status_record "$1" "$2" "$3"
  else
    printf '%s\n' "$4"
  fi
}

vm_status() {
  state=$(vm_state) || state=unavailable
  case "$state" in
    Running) vm_result=pass ;;
    Stopped) vm_result=stopped ;;
    Broken) vm_result=fail ;;
    *) vm_result=unknown ;;
  esac
  status_line vm "$vm_result" "$state" "VM: ${state:-unavailable}"
  [ "$vm_result" = pass ]
}

host_proxy_status() {
  if /usr/bin/nc -z -G 2 -w 2 127.0.0.1 "$host_proxy_port" >/dev/null 2>&1; then
    status_line host_proxy pass reachable "Host Clash upstream (127.0.0.1:$host_proxy_port): reachable"
  else
    status_line host_proxy fail unreachable "Host Clash upstream (127.0.0.1:$host_proxy_port): unreachable"
    return 1
  fi
}

status_snapshot() {
  rc=0
  vm_status || rc=1
  if [ "$status_format" = records ]; then
    agent_status "$vm_label" vm_agent || rc=1
  else
    printf '%s\n' 'VM LaunchAgent:'
    agent_status "$vm_label" || rc=1
  fi
  host_proxy_status || rc=1
  if [ "$status_format" = records ]; then
    agent_status "$label" tunnel_agent || rc=1
  else
    printf 'Reverse tunnel (%s) LaunchAgent:\n' "$vm_tunnel_port"
    agent_status "$label" || rc=1
  fi
  if [ "$state" = Running ]; then
    if tunnel_listening; then
      status_line tunnel_listener pass listening "  VM 127.0.0.1:$vm_tunnel_port: listening"
    else
      case "$?" in
        1) status_line tunnel_listener fail not_listening "  VM 127.0.0.1:$vm_tunnel_port: not listening" ;;
        *) status_line tunnel_listener unknown unavailable "  VM 127.0.0.1:$vm_tunnel_port: unavailable" ;;
      esac
      rc=1
    fi
    if [ "$status_format" = records ]; then
      vm_services_status | awk -F '\t' '
        $1 == "check" && ($2 ~ /^(nftables|systemd-networkd|mihomo|orca-serve)\.service$/ || $2 ~ /^(orca_usage|firewall)$/) { print }
        $1 == "extra" && $2 ~ /^(guest_tz|guest_locale|dns_isolation|ipv6_isolation|systemd_hardening|claude_env_hygiene|guest_fonts|guest_mounts)$/ { print }
      '
    else
      printf '%s\n' 'VM services:'
      vm_services_status || {
        [ "$?" -eq 1 ] || printf '%s\n' '  unavailable'
        rc=1
      }
    fi
  elif [ "$status_format" = text ]; then
    printf '  VM 127.0.0.1:%s: unavailable\nVM services: unavailable\n' "$vm_tunnel_port"
  fi

  if [ "$status_format" = records ]; then
    orca_status || rc=1
    if [ "$state" = Running ]; then
      SANDBOX_DIAGNOSTIC_STATE_DIR="$state_dir" "$browser_script" --status-record || rc=1
    fi
    clash_first_hop_status || rc=1
  else
    printf 'Orca paired runtime (%s): ' "$orca_env"
    orca_status || rc=1
    "$browser_script" --status || rc=1
    if [ "${1:-}" = --egress ]; then
      "$browser_script" --egress || rc=1
      clash_first_hop_status || rc=1
    fi
  fi
  return "$rc"
}

usage() {
  printf '%s\n' "Usage: $0 {status [--egress|--json]|ready [--json]|dashboard|tunnel-stop|tunnel-start|vm-start|vm-stop|browser|browser-stop}" >&2
  exit 64
}

ensure_lifecycle_lock() {
  lock_path="$state_dir/.vm-lifecycle.lock"
  lock_rc=0
  /usr/bin/python3 -I - "$lock_path" "${1:-}" <<'PY' || lock_rc=$?
import errno, fcntl, os, stat, sys

lock_path, cmd = sys.argv[1], sys.argv[2]
def safe_warn(msg):
    try:
        sys.stderr.write(msg + "\n")
        sys.stderr.flush()
    except OSError:
        try:
            sys.stderr = open(os.devnull, "w")
        except OSError:
            sys.stderr = None

if os.environ.get("_SANDBOX_LOCK_SUPERVISED") == "1":
    probe = None
    try:
        st_path = os.lstat(lock_path)
        if stat.S_ISREG(st_path.st_mode):
            probe = os.open(lock_path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
            try:
                fcntl.flock(probe, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except OSError as err:
                if err.errno in (errno.EAGAIN, errno.EWOULDBLOCK, errno.EACCES):
                    sys.exit(0)
                raise
            try:
                fcntl.flock(probe, fcntl.LOCK_UN)
            except OSError:
                pass
    except OSError:
        pass
    finally:
        if probe is not None:
            try:
                os.close(probe)
            except OSError:
                pass
if os.environ.get("_SANDBOX_LOCK_REEXEC") == "1":
    if cmd == "vm-stop":
        safe_warn(f"Warning: continuing emergency vm-stop without lock verification ({lock_path})")
        sys.exit(3)
    safe_warn(f"Failed to verify VM lifecycle lock: {lock_path}")
    sys.exit(1)
if cmd == "vm-stop":
    try:
        os.lstat(lock_path)
    except FileNotFoundError:
        try:
            tfd = os.open(lock_path, os.O_RDWR | os.O_CREAT | getattr(os, "O_NOFOLLOW", 0), 0o600)
            os.close(tfd)
        except OSError as err:
            if err.errno in (errno.EACCES, errno.EROFS, errno.ENOSPC, errno.EPERM):
                safe_warn(f"Warning: cannot create {lock_path} ({err}); continuing emergency vm-stop.")
                sys.exit(3)
sys.exit(2)
PY
  if [ "$lock_rc" -eq 0 ]; then
    return 0
  elif [ "$lock_rc" -eq 3 ]; then
    return 3
  elif [ "$lock_rc" -ne 2 ]; then
    exit "$lock_rc"
  fi
  ctl_path="$script_dir/$(basename -- "$0")"
  exec /usr/bin/python3 -I - "$lock_path" "$ctl_path" "$@" <<'PY'
import errno, fcntl, os, signal, stat, subprocess, sys, time

lock_path, ctl_path = sys.argv[1], sys.argv[2]
argv = sys.argv[3:]
is_stop = bool(argv and argv[0] == "vm-stop")
flags = os.O_RDWR | os.O_CREAT | getattr(os, "O_NOFOLLOW", 0)
fd = None
rdonly_lock = False
locked = False
proc = None
rc = 1
epoch_err = False

def safe_warn(msg):
    try:
        sys.stderr.write(msg + "\n")
        sys.stderr.flush()
    except OSError:
        try:
            sys.stderr = open(os.devnull, "w")
        except OSError:
            sys.stderr = None

def bump_epoch(lock_fd):
    os.lseek(lock_fd, 0, os.SEEK_SET)
    raw = os.read(lock_fd, 64).decode("ascii", errors="ignore").strip()
    cur = int(raw) if raw.isdecimal() else 0
    nxt = cur + 1
    os.lseek(lock_fd, 0, os.SEEK_SET)
    os.write(lock_fd, f"{nxt}\n".encode("ascii"))
    os.ftruncate(lock_fd, os.lseek(lock_fd, 0, os.SEEK_CUR))

try:
    try:
        fd = os.open(lock_path, flags, 0o600)
    except OSError as open_err:
        if is_stop and open_err.errno in (errno.EACCES, errno.EROFS, errno.ENOSPC, errno.EPERM):
            safe_warn(f"Warning: cannot open {lock_path} writable ({open_err}); continuing vm-stop.")
            epoch_err = True
            rdonly_lock = True
            try:
                fd = os.open(lock_path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
            except OSError:
                fd = None
        else:
            raise

    if fd is not None:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode):
            safe_warn(f"Refusing non-regular VM lifecycle lock file: {lock_path}")
            if not is_stop:
                sys.exit(1)
            epoch_err = True
            os.close(fd)
            fd = None
        else:
            if not rdonly_lock:
                try:
                    os.fchmod(fd, 0o600)
                except OSError as chmod_err:
                    if not is_stop:
                        raise
                    safe_warn(f"Warning: cannot chmod {lock_path} ({chmod_err}); continuing vm-stop.")
                    epoch_err = True
            for attempt in range(3):
                try:
                    fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    locked = True
                    break
                except OSError as err:
                    if err.errno in (errno.EAGAIN, errno.EWOULDBLOCK, errno.EACCES):
                        if attempt == 2:
                            safe_warn(f"Another VM lifecycle operation is already in progress ({lock_path}).")
                            sys.exit(75)
                        time.sleep(0.002)
                    else:
                        raise
            if not rdonly_lock:
                try:
                    bump_epoch(fd)
                except OSError as err:
                    safe_warn(f"Warning: failed to update lifecycle epoch in {lock_path}: {err}")
                    epoch_err = True

    child_env = {**os.environ, "_SANDBOX_LOCK_SUPERVISED": "1", "_SANDBOX_LOCK_REEXEC": "1"}
    child_env.pop("SANDBOX_LIFECYCLE_LOCK_FD", None)
    term_state = {"sig": None}
    if is_stop:
        signal.signal(signal.SIGINT, signal.SIG_IGN)
        signal.signal(signal.SIGTERM, signal.SIG_IGN)
    else:
        def on_term(signum, _frame):
            if term_state["sig"] is None:
                term_state["sig"] = signum
        signal.signal(signal.SIGINT, on_term)
        signal.signal(signal.SIGTERM, on_term)

    if not is_stop and term_state["sig"] is not None:
        rc = 128 + term_state["sig"]
    else:
        proc = subprocess.Popen(
            ["/bin/sh", ctl_path, *argv],
            close_fds=True,
            start_new_session=True,
            env=child_env,
        )
        if is_stop:
            rc = proc.wait()
        else:
            while True:
                if term_state["sig"] is not None:
                    break
                try:
                    rc = proc.wait(timeout=0.05)
                    break
                except subprocess.TimeoutExpired:
                    continue
            if term_state["sig"] is not None:
                pgid = proc.pid
                try:
                    os.killpg(pgid, signal.SIGTERM)
                except (ProcessLookupError, PermissionError):
                    pass
                kill_deadline = time.monotonic() + 3.0
                while time.monotonic() < kill_deadline:
                    if proc.poll() is None:
                        try:
                            proc.wait(timeout=0.05)
                        except subprocess.TimeoutExpired:
                            pass
                    if proc.poll() is not None:
                        try:
                            os.killpg(pgid, 0)
                        except (ProcessLookupError, PermissionError):
                            break
                    time.sleep(0.02)
                else:
                    try:
                        os.killpg(pgid, signal.SIGKILL)
                    except (ProcessLookupError, PermissionError):
                        pass
                    if proc.poll() is None:
                        proc.wait()
                    pg_wait = time.monotonic() + 1.0
                    while time.monotonic() < pg_wait:
                        try:
                            os.killpg(pgid, 0)
                        except (ProcessLookupError, PermissionError):
                            break
                        time.sleep(0.02)
                rc = 128 + term_state["sig"]
        if rc == 0 and epoch_err:
            rc = 1
except OSError as err:
    safe_warn(f"Cannot acquire VM lifecycle lock {lock_path}: {err}")
    if is_stop and proc is None:
        child_env = {**os.environ, "_SANDBOX_LOCK_SUPERVISED": "1", "_SANDBOX_LOCK_REEXEC": "1"}
        child_env.pop("SANDBOX_LIFECYCLE_LOCK_FD", None)
        signal.signal(signal.SIGINT, signal.SIG_IGN)
        signal.signal(signal.SIGTERM, signal.SIG_IGN)
        proc = subprocess.Popen(["/bin/sh", ctl_path, *argv], close_fds=True, start_new_session=True, env=child_env)
        proc.wait()
    rc = 1
finally:
    if proc is not None and proc.poll() is None:
        rc = proc.wait()
    if fd is not None:
        if locked and not rdonly_lock:
            try:
                bump_epoch(fd)
            except OSError as err:
                safe_warn(f"Warning: failed to finalize lifecycle epoch in {lock_path}: {err}")
                if rc == 0:
                    rc = 1
            try:
                fcntl.flock(fd, fcntl.LOCK_UN)
            except OSError:
                pass
        elif locked:
            try:
                fcntl.flock(fd, fcntl.LOCK_UN)
            except OSError:
                pass
        try:
            os.close(fd)
        except OSError:
            pass
sys.exit(rc)
PY
}

case "$ready_stage" in
  config)
    printf '%s\0' "$ENV_NAME" "$LIMA_BIN" "$LIMA_HOME" "$LIMA_INSTANCE" "$SSH_HOST" "$ORCA_ENV" \
      "$GUEST_USER" "$GUEST_UID" "$HOST_PROXY_PORT" "$VM_TUNNEL_PORT" "$EGRESS_IP" "$EGRESS_TZ" "$orca_cli"
    exit
    ;;
  host)
    vm_status
    agent_status "$vm_label" vm_agent
    host_proxy_status
    agent_status "$label" tunnel_agent
    orca_status
    (
      . "$env_file" >&2
      vds_ip="${LANDING_IP:-$EGRESS_IP}"
      export FIRST_HOP_SHA256 ASVM_UDP_GROUP HOST_PROXY_PORT
      clash_first_hop_status
    )
    exit
    ;;
  guest)
    vm_services_status
    exit
    ;;
esac

case "${1:-}" in
  status)
    case "$#:${2:-}" in
      1:|2:--egress) status_snapshot "${2:-}" ;;
      2:--json) status_snapshot | SANDBOX_LIMA_YAML="$lima_home/$lima_instance/lima.yaml" /usr/bin/python3 -I "$script_dir/status-panel.py" --pack "$env_name" ;;
      *) usage ;;
    esac
    ;;
  dashboard)
    [ "$#" -eq 1 ] || usage
    exec /usr/bin/python3 -I "$script_dir/status-panel.py" "$state_dir"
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
    [ "$#" -eq 1 ] || usage
    ensure_lifecycle_lock "$@"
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
    [ "$#" -eq 1 ] || usage
    rc=0
    ensure_lifecycle_lock "$@" || rc=1
    # Always cut egress tunnel first (fail-closed even if Lima stop or vm_state fails).
    tunnel_stop || rc=1
    if ! state=$(vm_state); then
      state=unavailable
      rc=1
    fi
    if [ "$state" = Running ]; then
      /usr/bin/python3 -I - "$lima" "$lima_home" "$lima_instance" "${SANDBOX_LIMA_STOP_TIMEOUT:-45}" <<'PY' || rc=1
import os, signal, subprocess, sys

lima, lima_home, inst, raw_timeout = sys.argv[1:5]
timeout = max(0.1, float(raw_timeout))
env = {**os.environ, "LIMA_HOME": lima_home}
proc = subprocess.Popen([lima, "stop", inst], env=env, start_new_session=True)
try:
    sys.exit(proc.wait(timeout=timeout))
except subprocess.TimeoutExpired:
    try:
        os.killpg(proc.pid, signal.SIGTERM)
    except ProcessLookupError:
        pass
    try:
        proc.wait(timeout=3)
    except subprocess.TimeoutExpired:
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        proc.wait()
    try:
        sys.stderr.write(f"Timed out waiting {timeout:g}s for {lima} stop {inst}; continuing cleanup.\n")
        sys.stderr.flush()
    except OSError:
        try:
            sys.stderr = open(os.devnull, "w")
        except OSError:
            sys.stderr = None
    sys.exit(124)
PY
    fi
    if launchctl print "$domain/$vm_label" >/dev/null 2>&1; then
      launchctl bootout "$domain/$vm_label" || rc=1
    fi
    exit "$rc"
    ;;
  *) usage ;;
esac
