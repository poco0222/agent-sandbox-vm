#!/bin/sh
set -eu
script_dir="$(cd -- "$(dirname -- "$0")" && pwd)"
state_dir="$script_dir"
status_format=text
if [ "${1:-}" = status ] && [ "${2:-}" = --json ]; then
  status_format=records
  state_dir="${SANDBOX_DIAGNOSTIC_STATE_DIR:-$script_dir}"
fi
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

tunnel_listening() {
  vm_ssh "ports=\$(ss -H -ltn \"src 127.0.0.1 and sport = :$vm_tunnel_port\") || exit 2; test -n \"\$ports\""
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
        }'
    else
      case "$?" in
        113) status_record "$2" fail unloaded ;;
        *) status_record "$2" unknown unavailable ;;
      esac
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
  vm_ssh "guest_user='$guest_user' guest_uid='$guest_uid' vm_tunnel_port='$vm_tunnel_port' format='$status_format'; "'
    rc=0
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
import socket
import sys

vds_ip = sys.argv[1]
records = sys.argv[2:] == ["records"]

def unavailable(code, text):
    if records:
        print("clash\t" + json.dumps({"clash_rules": {"status": "unknown", "value": code}}))
    else:
        print(f"Host Clash first-hop ({vds_ip}): unavailable ({text})")
    sys.exit(1)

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
    unavailable("no_socket", "control socket not found")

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
    unavailable("controller_unavailable", str(err))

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
forbidden_count = unknown_count = mismatch_count = 0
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

if records:
    def fingerprint(value):
        return sha256(json.dumps(value, sort_keys=True).encode()).hexdigest()

    def display_label(value):
        if any(marker in value for marker in ("://", "Bearer ", "?", "\\")):
            return "[…]"
        return "".join(char for char in value if char.isprintable())[:90]

    live_status = "not_run"
    if forbidden_count or mismatch_count:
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
    runtime = response["result"]["runtime"]
    state = runtime["state"]
    connection = runtime["connectionState"]
    healthy = response["ok"] and runtime["reachable"] and (state, connection) == ("ready", "connected")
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

status_snapshot() {
  rc=0
  state=$(vm_state) || state=unavailable
  case "$state" in
    Running) vm_result=pass ;;
    Stopped) vm_result=stopped ;;
    Broken) vm_result=fail ;;
    *) vm_result=unknown ;;
  esac
  status_line vm "$vm_result" "$state" "VM: ${state:-unavailable}"
  if [ "$status_format" = records ]; then
    agent_status "$vm_label" vm_agent
  else
    printf '%s\n' 'VM LaunchAgent:'
    agent_status "$vm_label" || rc=1
  fi
  [ "$state" = Running ] || rc=1

  if /usr/bin/nc -z -G 2 -w 2 127.0.0.1 "$host_proxy_port" >/dev/null 2>&1; then
    status_line host_proxy pass reachable "Host Clash upstream (127.0.0.1:$host_proxy_port): reachable"
  else
    status_line host_proxy fail unreachable "Host Clash upstream (127.0.0.1:$host_proxy_port): unreachable"
    rc=1
  fi

  if [ "$status_format" = records ]; then
    agent_status "$label" tunnel_agent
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
      vm_services_status | awk -F '\t' '$1 == "check" &&
        ($2 ~ /^(nftables|systemd-networkd|mihomo|orca-serve)\.service$/ || $2 ~ /^(orca_usage|firewall)$/)'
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
  printf '%s\n' "Usage: $0 {status [--egress|--json]|dashboard|tunnel-stop|tunnel-start|vm-start|vm-stop|browser|browser-stop}" >&2
  exit 64
}

case "${1:-}" in
  status)
    case "$#:${2:-}" in
      1:|2:--egress) status_snapshot "${2:-}" ;;
      2:--json) status_snapshot | /usr/bin/python3 -I "$script_dir/status-panel.py" --pack "$env_name" ;;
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
  *) usage ;;
esac
