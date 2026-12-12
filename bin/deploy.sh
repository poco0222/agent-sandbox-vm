#!/bin/sh
set -eu

repo_root="$(cd -- "$(dirname -- "$0")/.." && pwd)"

usage() {
  printf '%s\n' "Usage: $0 [--dry-run] [--diff] [--no-reload] [--init] <env-name>" >&2
  exit 64
}

dry_run=0
diff_only=0
no_reload=0
allow_init=0
env_arg=""

for arg in "$@"; do
  case "$arg" in
    --dry-run) dry_run=1 ;;
    --diff) diff_only=1 ;;
    --no-reload) no_reload=1 ;;
    --init) allow_init=1 ;;
    -h|--help) usage ;;
    -*) usage ;;
    *)
      [ -z "$env_arg" ] || usage
      env_arg="$arg"
      ;;
  esac
done

[ -n "$env_arg" ] || usage

if [ "$diff_only" -eq 1 ] && { [ "$dry_run" -eq 1 ] || [ "$allow_init" -eq 1 ] || [ "$no_reload" -eq 1 ]; }; then
  printf '%s\n' "--diff cannot be combined with --dry-run, --init, or --no-reload." >&2
  exit 64
fi

case "$repo_root" in
  "$HOME"/DevTools/tools/asvm/releases/*) env_dir="$HOME/DevTools/state/asvm/envs/$env_arg" ;;
  *) env_dir="$repo_root/envs/$env_arg" ;;
esac
env_file="$env_dir/env.sh"
if [ ! -f "$env_file" ]; then
  printf 'Environment profile not found: %s\n' "$env_file" >&2
  exit 1
fi

# Validate the profile in a clean environment (only HOME) so ambient shell exports
# cannot mask variables missing from env.sh.
/usr/bin/env -i HOME="$HOME" /bin/sh -eu -c '
  . "$1"
  for var in ENV_NAME STATE_DIR LIMA_BIN LIMA_HOME LIMA_INSTANCE SSH_HOST ORCA_ENV \
             GUEST_USER GUEST_UID HOST_PROXY_PORT VM_TUNNEL_PORT BROWSER_VNC_PORT \
             EGRESS_IP EGRESS_TZ; do
    eval "val=\${$var:-}"
    if [ -z "$val" ]; then
      printf "%s required in %s\n" "$var" "$1" >&2
      exit 1
    fi
  done
' _ "$env_file"

# Clear ambient profile variables before sourcing so optional fields
# come strictly from env.sh rather than caller environment.
unset ENV_NAME STATE_DIR LIMA_BIN LIMA_HOME LIMA_INSTANCE SSH_HOST SSH_LOCAL_PORT \
      ORCA_PORT ORCA_ENV GUEST_USER GUEST_UID HOST_PROXY_PORT VM_TUNNEL_PORT \
      BROWSER_VNC_PORT EGRESS_IP EGRESS_TZ \
      AGENTSPEED_KEY_FILE ASVM_COMMAND_PATH ORCA_CLI_COMMAND
. "$env_file"

asvm_path="${ASVM_COMMAND_PATH:-}"
case "$asvm_path" in
  ''|/*/asvm) ;;
  *) printf '%s\n' 'ASVM_COMMAND_PATH must be an absolute path ending in /asvm.' >&2; exit 64 ;;
esac
if [ -n "$asvm_path" ] && { [ -L "$asvm_path" ] || { [ -e "$asvm_path" ] && [ ! -f "$asvm_path" ]; }; }; then
  printf 'ASVM_COMMAND_PATH must point to a regular file or an unused path: %s\n' "$asvm_path" >&2
  exit 1
fi

# Validate EGRESS_TZ upfront
/usr/bin/python3 -I - "$EGRESS_TZ" <<'PY'
import sys
from zoneinfo import ZoneInfo

ZoneInfo(sys.argv[1])
PY

lima_bin_dir="$(dirname -- "$LIMA_BIN")"
agents_dir="$HOME/Library/LaunchAgents"
lima_yaml_src="$env_dir/$LIMA_INSTANCE.yaml"
live_lima_yaml="$LIMA_HOME/$LIMA_INSTANCE/lima.yaml"

# Guard against deploying/bootstrapping LaunchAgents for a non-existent or empty Lima instance.
if [ "$dry_run" -eq 0 ] && [ "$diff_only" -eq 0 ] && [ "$allow_init" -eq 0 ] && [ ! -f "$live_lima_yaml" ]; then
  printf 'Live Lima config not found: %s (refusing to deploy; create instance first or pass --init).\n' "$live_lima_yaml" >&2
  exit 1
fi

tmpdir="$(mktemp -d "${TMPDIR:-/tmp}/agent-sandbox-deploy.XXXXXX")"
trap 'rm -rf "$tmpdir"' EXIT

# Pre-validate host scripts & Lima YAML
sh -n "$repo_root/host/ctl.sh"
sh -n "$repo_root/host/proxy-tunnel.sh"
sh -n "$repo_root/host/open-claude-browser.sh"
/usr/bin/python3 -I - "$repo_root/host/status-panel.py" "$tmpdir/status-panel.pyc" \
  "$repo_root/host/guest-firefox-audit.py" "$tmpdir/guest-firefox-audit.pyc" <<'PY'
import py_compile
import sys

py_compile.compile(sys.argv[1], cfile=sys.argv[2], doraise=True)
py_compile.compile(sys.argv[3], cfile=sys.argv[4], doraise=True)
PY
if [ -n "$asvm_path" ]; then
  /usr/bin/python3 -I - "$repo_root/templates/asvm.sh.tmpl" "$tmpdir/asvm" "$STATE_DIR/ctl.sh" <<'PY'
from pathlib import Path
from shlex import quote
import sys

src, dst, ctl = sys.argv[1:]
Path(dst).write_text(Path(src).read_text().replace("__ASVM_CTL__", quote(ctl)))
PY
  sh -n "$tmpdir/asvm"
  if [ -f "$asvm_path" ] && ! cmp -s "$tmpdir/asvm" "$asvm_path"; then
    echo "已有其他 asvm 命令，拒绝覆盖。" >&2
    exit 1
  fi
fi
if [ -f "$lima_yaml_src" ]; then
  if [ ! -x "$LIMA_BIN" ]; then
    printf 'limactl not executable: %s\n' "$LIMA_BIN" >&2
    exit 1
  fi
  LIMA_HOME="$LIMA_HOME" "$LIMA_BIN" validate "$lima_yaml_src" >/dev/null
elif [ "$dry_run" -eq 0 ] && [ "$allow_init" -eq 0 ]; then
  printf 'Source Lima YAML missing: %s (cannot verify instance drift)\n' "$lima_yaml_src" >&2
  exit 1
fi

render_template() {
  src="$1"
  dst="$2"
  /usr/bin/python3 -I - "$src" "$dst" \
    "$ENV_NAME" "$STATE_DIR" "$LIMA_BIN" "$lima_bin_dir" "$LIMA_HOME" "$LIMA_INSTANCE" "${AGENTSPEED_KEY_FILE:-}" <<'PY'
from pathlib import Path
import sys

src, dst, env_name, state_dir, lima_bin, lima_bin_dir, lima_home, lima_instance, key_file = sys.argv[1:10]
text = Path(src).read_text(encoding="utf-8")
replacements = {
    "__ENV_NAME__": env_name,
    "__STATE_DIR__": state_dir,
    "__LIMA_BIN__": lima_bin,
    "__LIMA_BIN_DIR__": lima_bin_dir,
    "__LIMA_HOME__": lima_home,
    "__LIMA_INSTANCE__": lima_instance,
    "__AGENTSPEED_KEY_FILE__": key_file,
}
for k, v in replacements.items():
    text = text.replace(k, v)
if "__" in text:
    for line in text.splitlines():
        if "__" in line:
            raise RuntimeError(f"Unreplaced placeholder in {src}: {line}")
Path(dst).write_text(text, encoding="utf-8")
PY
  plutil -lint "$dst" >/dev/null
}

render_template "$repo_root/templates/launchd/vm.plist.tmpl" "$tmpdir/local.$ENV_NAME.vm.plist"
render_template "$repo_root/templates/launchd/proxy-tunnel.plist.tmpl" "$tmpdir/local.$ENV_NAME.proxy-tunnel.plist"
if [ -n "${AGENTSPEED_KEY_FILE:-}" ]; then
  render_template "$repo_root/templates/launchd/agentspeed-key.plist.tmpl" "$tmpdir/local.$ENV_NAME.agentspeed-key.plist"
fi

drift=0
plists_changed=""

normalize_mode() {
  printf '%s' "$1" | sed 's/^0*//'
}

safe_diff() {
  # Unified diff with full-file redaction for single-line secrets, multi-line PEM blocks,
  # and multi-line YAML block-scalar secret values.
  /usr/bin/python3 -I - "$1" "$2" <<'PY'
import difflib, re, sys
from pathlib import Path

p1, p2 = Path(sys.argv[1]), Path(sys.argv[2])
a = p1.read_text(encoding="utf-8", errors="replace").splitlines(keepends=True)
b = p2.read_text(encoding="utf-8", errors="replace").splitlines(keepends=True)

pem_begin = re.compile(r"BEGIN [A-Z0-9 ]*PRIVATE KEY")
pem_end = re.compile(r"END [A-Z0-9 ]*PRIVATE KEY")
key_names = r"(?:password|secret|token|private[-_]?key|pre[-_]?shared[-_]?key|api[-_]?key|auth[-_]?token|access[-_]?token)"
yaml_block = re.compile(
    rf"^(\s*(?:-\s+)?)[\"']?{key_names}[\"']?\s*:\s*[|>][+-0-9]*[ \t]*(?:#.*)?$",
    re.I,
)
single_line = re.compile(
    rf"(\bsk-ant-[A-Za-z0-9_-]{{10,}}|"
    rf"\bBearer\s+[A-Za-z0-9._-]{{20,}}|"
    rf"[\"']{key_names}[\"']\s*[:=]\s*[\"'](?!\{{)[^\"']{{8,}}[\"']|"
    rf"{key_names}[\"']?\s*[:=]\s*[\"']?(?!\{{)[^\s\"']{{8,}})",
    re.I,
)

def build_mask(lines):
    mask = [False] * len(lines)
    in_pem = False
    yaml_indent = None
    for idx, line in enumerate(lines):
        stripped = line.rstrip("\r\n")
        if in_pem:
            mask[idx] = True
            if pem_end.search(stripped):
                in_pem = False
            continue
        if yaml_indent is not None:
            if stripped.strip() == "" or (len(stripped) - len(stripped.lstrip(" \t"))) > yaml_indent:
                mask[idx] = True
                if pem_begin.search(stripped) and not pem_end.search(stripped):
                    in_pem = True
                continue
            yaml_indent = None
        if pem_begin.search(stripped):
            mask[idx] = True
            if not pem_end.search(stripped):
                in_pem = True
            continue
        m_blk = yaml_block.match(stripped)
        if m_blk:
            mask[idx] = True
            yaml_indent = len(m_blk.group(1))
            continue
        if single_line.search(stripped):
            mask[idx] = True
    return mask

mask_a = build_mask(a)
mask_b = build_mask(b)

def emit(prefix, line, sensitive):
    if sensitive:
        print(f"{prefix}<REDACTED SENSITIVE DIFF LINE>")
    else:
        sys.stdout.write(prefix + (line if line.endswith("\n") else line + "\n"))

def fmt_range(start, stop):
    length = stop - start
    beg = start + 1 if length else start
    return f"{beg}" if length == 1 else f"{beg},{length}"

header_printed = False
for group in difflib.SequenceMatcher(None, a, b).get_grouped_opcodes(3):
    if not header_printed:
        print(f"--- {p1}")
        print(f"+++ {p2}")
        header_printed = True
    first, last = group[0], group[-1]
    print(f"@@ -{fmt_range(first[1], last[2])} +{fmt_range(first[3], last[4])} @@")
    for tag, i1, i2, j1, j2 in group:
        if tag == "equal":
            for off in range(i2 - i1):
                emit(" ", a[i1 + off], mask_a[i1 + off] or mask_b[j1 + off])
        else:
            if tag in ("replace", "delete"):
                for k in range(i1, i2):
                    emit("-", a[k], mask_a[k])
            if tag in ("replace", "insert"):
                for k in range(j1, j2):
                    emit("+", b[k], mask_b[k])
PY
}

sync_file() {
  src="$1"
  dst="$2"
  mode="$3"
  tag="$4"

  want_mode=$(normalize_mode "$mode")
  cur_mode=""
  if [ -f "$dst" ]; then
    cur_mode=$(stat -f '%Lp' "$dst" 2>/dev/null || printf '')
  fi

  content_same=0
  if [ -f "$dst" ] && cmp -s "$src" "$dst"; then
    content_same=1
  fi
  mode_same=0
  if [ -f "$dst" ] && [ "$cur_mode" = "$want_mode" ]; then
    mode_same=1
  fi

  if [ "$content_same" -eq 1 ] && [ "$mode_same" -eq 1 ]; then
    if [ "$diff_only" -eq 0 ]; then
      printf '  [ok]      %s (mode %s)\n' "$dst" "$mode"
    fi
    return 0
  fi

  drift=1
  if [ "$diff_only" -eq 1 ]; then
    if [ ! -f "$dst" ]; then
      printf '  [drift]   %s (missing on target)\n' "$dst"
    else
      if [ "$content_same" -eq 0 ]; then
        printf '  [drift]   %s (content differs)\n' "$dst"
        safe_diff "$dst" "$src"
      fi
      if [ "$mode_same" -eq 0 ]; then
        printf '  [drift]   %s (mode %s != expected %s)\n' "$dst" "${cur_mode:-unknown}" "$want_mode"
      fi
    fi
    return 0
  fi

  if [ "$dry_run" -eq 1 ]; then
    if [ "$content_same" -eq 1 ] && [ "$mode_same" -eq 0 ]; then
      printf '  [dry-run] would chmod %s (%s -> %s)\n' "$dst" "${cur_mode:-unknown}" "$mode"
    else
      printf '  [dry-run] would update %s (mode %s)\n' "$dst" "$mode"
    fi
    return 0
  fi

  mkdir -p "$(dirname -- "$dst")"
  if [ "$content_same" -eq 1 ] && [ "$mode_same" -eq 0 ]; then
    chmod "$mode" "$dst"
    printf '  [chmod]   %s (%s -> %s)\n' "$dst" "${cur_mode:-unknown}" "$mode"
    return 0
  fi

  tmp_target="$dst.deploy.$$"
  cp "$src" "$tmp_target"
  chmod "$mode" "$tmp_target"
  mv -f "$tmp_target" "$dst"
  printf '  [updated] %s (mode %s)\n' "$dst" "$mode"
  if [ "$tag" = "plist" ]; then
    plists_changed="$plists_changed $dst"
  fi
}

check_state_dir_mode() {
  if [ ! -d "$STATE_DIR" ]; then
    if [ "$diff_only" -eq 1 ]; then
      printf '  [drift]   %s (directory missing)\n' "$STATE_DIR"
      drift=1
    elif [ "$dry_run" -eq 1 ]; then
      printf '  [dry-run] would create %s (mode 0700)\n' "$STATE_DIR"
      drift=1
    fi
    return 0
  fi
  dir_mode=$(stat -f '%Lp' "$STATE_DIR" 2>/dev/null || printf '')
  if [ "$dir_mode" != "700" ]; then
    drift=1
    if [ "$diff_only" -eq 1 ]; then
      printf '  [drift]   %s (dir mode %s != expected 700)\n' "$STATE_DIR" "${dir_mode:-unknown}"
    elif [ "$dry_run" -eq 1 ]; then
      printf '  [dry-run] would chmod %s (%s -> 0700)\n' "$STATE_DIR" "${dir_mode:-unknown}"
    fi
  fi
}

check_live_lima_yaml() {
  if [ ! -f "$lima_yaml_src" ]; then
    if [ "$dry_run" -eq 1 ] || [ "$allow_init" -eq 1 ]; then
      printf '  [info]    no source Lima YAML at %s\n' "$lima_yaml_src"
      return 0
    fi
    printf '  [drift]   source Lima YAML missing: %s\n' "$lima_yaml_src"
    drift=1
    return 0
  fi
  if [ ! -f "$live_lima_yaml" ]; then
    if [ "$dry_run" -eq 1 ] || [ "$allow_init" -eq 1 ]; then
      printf '  [info]    live Lima config not present yet: %s\n' "$live_lima_yaml"
      return 0
    fi
    printf '  [drift]   live Lima config missing: %s\n' "$live_lima_yaml"
    drift=1
    return 0
  fi
  expanded="$tmpdir/expanded-lima.yaml"
  LIMA_HOME="$LIMA_HOME" "$LIMA_BIN" template copy --embed-all "$lima_yaml_src" "$expanded" >/dev/null
  if cmp -s "$expanded" "$live_lima_yaml"; then
    if [ "$diff_only" -eq 0 ]; then
      printf '  [ok]      %s (matches expanded %s)\n' "$live_lima_yaml" "$lima_yaml_src"
    fi
  else
    drift=1
    printf '  [drift]   %s differs from expanded %s (apply via limactl edit / recreate)\n' "$live_lima_yaml" "$lima_yaml_src"
    if [ "$diff_only" -eq 1 ]; then
      safe_diff "$live_lima_yaml" "$expanded"
    fi
  fi
}

# Returns: 0 = loaded, 1 = verified not loaded (exit 113), 2 = query failed (fail-closed).
launchd_service_state() {
  target="$1"
  lc_rc=0
  launchctl print "$target" >/dev/null 2>&1 || lc_rc=$?
  case "$lc_rc" in
    0) return 0 ;;
    113) return 1 ;;
    *)
      printf 'Failed to query LaunchAgent %s (launchctl print exit %d).\n' "$target" "$lc_rc" >&2
      return 2
      ;;
  esac
}

handle_legacy_state_file() {
  legacy_path="$1"
  drift=1
  if [ "$diff_only" -eq 1 ]; then
    printf '  [drift]   legacy schedule state file present: %s\n' "$legacy_path"
  elif [ "$dry_run" -eq 1 ]; then
    printf '  [dry-run] would remove legacy schedule state file: %s\n' "$legacy_path"
  else
    rm -f "$legacy_path"
    printf '  [removed] legacy schedule state file: %s\n' "$legacy_path"
  fi
}

printf 'Deploying environment: %s -> %s\n' "$ENV_NAME" "$STATE_DIR"

domain="gui/$(id -u)"

# Inspect and retire any legacy schedule LaunchAgent BEFORE updating host scripts so an active
# 60s schedule job cannot race against the new ctl.sh, and fail closed if launchctl cannot be queried.
legacy_sched_label="local.$ENV_NAME.schedule"
legacy_sched_plist="$agents_dir/$legacy_sched_label.plist"
legacy_sched_rc=0
launchd_service_state "$domain/$legacy_sched_label" || legacy_sched_rc=$?
[ "$legacy_sched_rc" -ne 2 ] || exit 1
legacy_sched_loaded=0
[ "$legacy_sched_rc" -eq 0 ] && legacy_sched_loaded=1

if [ -f "$legacy_sched_plist" ] || [ "$legacy_sched_loaded" -eq 1 ]; then
  drift=1
  if [ "$diff_only" -eq 1 ]; then
    printf '  [drift]   legacy schedule LaunchAgent still present: %s (loaded=%d)\n' "$legacy_sched_plist" "$legacy_sched_loaded"
  elif [ "$dry_run" -eq 1 ]; then
    if [ "$legacy_sched_loaded" -eq 1 ] && [ "$no_reload" -eq 1 ]; then
      printf '  [dry-run] --no-reload set; would leave loaded legacy %s until reloaded\n' "$legacy_sched_label"
    else
      printf '  [dry-run] would remove legacy schedule LaunchAgent: %s (loaded=%d)\n' "$legacy_sched_plist" "$legacy_sched_loaded"
    fi
  else
    if [ "$legacy_sched_loaded" -eq 1 ] && [ "$no_reload" -eq 1 ]; then
      printf '  [notice]  --no-reload set; legacy %s left loaded until reloaded\n' "$legacy_sched_label"
    else
      if [ "$legacy_sched_loaded" -eq 1 ]; then
        launchctl bootout "$domain/$legacy_sched_label"
        printf '  [unload]  booted out legacy %s\n' "$legacy_sched_label"
      fi
      if [ -f "$legacy_sched_plist" ]; then
        rm -f "$legacy_sched_plist"
        printf '  [removed] legacy schedule plist: %s\n' "$legacy_sched_plist"
      fi
    fi
  fi
fi

if [ "$dry_run" -eq 0 ] && [ "$diff_only" -eq 0 ]; then
  (umask 077 && mkdir -p "$STATE_DIR" && chmod 0700 "$STATE_DIR" && mkdir -p "$agents_dir")
else
  check_state_dir_mode
fi

# Sync proxy-tunnel.sh and ctl.sh before env.sh so an upgrading tunnel restart never hits removed ctl.sh subcommands or missing BLACKOUT_* vars.
sync_file "$repo_root/host/proxy-tunnel.sh" "$STATE_DIR/proxy-tunnel.sh" 0700 host
sync_file "$repo_root/host/ctl.sh" "$STATE_DIR/ctl.sh" 0700 host
sync_file "$env_file" "$STATE_DIR/env.sh" 0600 host
sync_file "$repo_root/host/open-claude-browser.sh" "$STATE_DIR/open-claude-browser.sh" 0700 host
sync_file "$repo_root/host/status-panel.py" "$STATE_DIR/status-panel.py" 0600 host
sync_file "$repo_root/host/status-panel.html" "$STATE_DIR/status-panel.html" 0600 host
sync_file "$repo_root/host/guest-firefox-audit.py" "$STATE_DIR/guest-firefox-audit.py" 0600 host
if [ -n "$asvm_path" ]; then
  sync_file "$tmpdir/asvm" "$asvm_path" 0700 host
fi

sync_file "$tmpdir/local.$ENV_NAME.vm.plist" "$agents_dir/local.$ENV_NAME.vm.plist" 0600 plist
sync_file "$tmpdir/local.$ENV_NAME.proxy-tunnel.plist" "$agents_dir/local.$ENV_NAME.proxy-tunnel.plist" 0600 plist

for legacy_state in .schedule-plist.sha256 .schedule-override .schedule.lock .drain-notified-date; do
  legacy_path="$STATE_DIR/$legacy_state"
  if [ -e "$legacy_path" ] || [ -L "$legacy_path" ]; then
    handle_legacy_state_file "$legacy_path"
  fi
done
for legacy_path in "$STATE_DIR"/.schedule-override.tmp.*; do
  [ -e "$legacy_path" ] || [ -L "$legacy_path" ] || continue
  tmp_name="${legacy_path##*/}"
  tmp_suffix="${tmp_name#.schedule-override.tmp.}"
  [ "$tmp_suffix" != "$tmp_name" ] || continue
  case "$tmp_suffix" in
    ''|*[!0-9]*) continue ;;
  esac
  handle_legacy_state_file "$legacy_path"
done

if [ -n "${AGENTSPEED_KEY_FILE:-}" ]; then
  sync_file "$tmpdir/local.$ENV_NAME.agentspeed-key.plist" "$agents_dir/local.$ENV_NAME.agentspeed-key.plist" 0600 plist
else
  orphan_label="local.$ENV_NAME.agentspeed-key"
  orphan_plist="$agents_dir/$orphan_label.plist"
  orphan_rc=0
  launchd_service_state "$domain/$orphan_label" || orphan_rc=$?
  [ "$orphan_rc" -ne 2 ] || exit 1
  orphan_loaded=0
  [ "$orphan_rc" -eq 0 ] && orphan_loaded=1
  if [ -f "$orphan_plist" ] || [ "$orphan_loaded" -eq 1 ]; then
    drift=1
    if [ "$diff_only" -eq 1 ]; then
      printf '  [drift]   orphan agentspeed-key LaunchAgent present while AGENTSPEED_KEY_FILE is empty: %s (loaded=%d)\n' "$orphan_plist" "$orphan_loaded"
    elif [ "$dry_run" -eq 1 ]; then
      if [ "$orphan_loaded" -eq 1 ] && [ "$no_reload" -eq 1 ]; then
        printf '  [dry-run] --no-reload set; would leave loaded orphan %s until reloaded\n' "$orphan_label"
      else
        printf '  [dry-run] would remove orphan agentspeed-key LaunchAgent: %s (loaded=%d)\n' "$orphan_plist" "$orphan_loaded"
      fi
    else
      if [ "$orphan_loaded" -eq 1 ] && [ "$no_reload" -eq 1 ]; then
        printf '  [notice]  --no-reload set; orphan %s left loaded until reloaded\n' "$orphan_label"
      else
        if [ "$orphan_loaded" -eq 1 ]; then
          launchctl bootout "$domain/$orphan_label"
        fi
        if [ -f "$orphan_plist" ]; then
          rm -f "$orphan_plist"
          printf '  [removed] orphan agentspeed-key plist: %s\n' "$orphan_plist"
        fi
      fi
    fi
  fi
fi

check_live_lima_yaml

if [ "$diff_only" -eq 1 ]; then
  if [ "$drift" -eq 0 ]; then
    printf 'Zero drift for %s.\n' "$ENV_NAME"
    exit 0
  fi
  exit 1
fi

if [ "$dry_run" -eq 1 ]; then
  printf 'Dry-run complete (drift=%d).\n' "$drift"
  exit 0
fi

if [ -n "$plists_changed" ]; then
  printf '  [notice]  plist(s) updated:%s (takes effect on next stop/start or manual reload)\n' "$plists_changed"
fi

printf 'Deploy complete for %s.\n' "$ENV_NAME"
