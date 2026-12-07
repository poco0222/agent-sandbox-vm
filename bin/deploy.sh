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

env_dir="$repo_root/envs/$env_arg"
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
             EGRESS_IP EGRESS_TZ BLACKOUT_START_HOUR BLACKOUT_END_HOUR; do
    eval "val=\${$var:-}"
    if [ -z "$val" ]; then
      printf "%s required in %s\n" "$var" "$1" >&2
      exit 1
    fi
  done
' _ "$env_file"

# Clear ambient profile variables before sourcing so optional fields (e.g. AGENTSPEED_KEY_FILE)
# come strictly from env.sh rather than caller environment.
unset ENV_NAME STATE_DIR LIMA_BIN LIMA_HOME LIMA_INSTANCE SSH_HOST SSH_LOCAL_PORT \
      ORCA_PORT ORCA_ENV GUEST_USER GUEST_UID HOST_PROXY_PORT VM_TUNNEL_PORT \
      BROWSER_VNC_PORT EGRESS_IP EGRESS_TZ BLACKOUT_START_HOUR BLACKOUT_END_HOUR \
      AGENTSPEED_KEY_FILE ORCA_CLI_COMMAND
. "$env_file"

# Validate EGRESS_TZ and blackout hours upfront
/usr/bin/python3 -I - "$EGRESS_TZ" "$BLACKOUT_START_HOUR" "$BLACKOUT_END_HOUR" <<'PY'
import sys
from zoneinfo import ZoneInfo

tz_name, s_raw, e_raw = sys.argv[1:4]
ZoneInfo(tz_name)
s, e = int(s_raw), int(e_raw)
if not (0 <= s <= 23 and 0 <= e <= 23) or s == e:
    raise SystemExit(f"Invalid blackout hours ({s}, {e}): require 0..23 and start != end.")
PY

lima_bin_dir="$(dirname -- "$LIMA_BIN")"
agents_dir="$HOME/Library/LaunchAgents"
lima_yaml_src="$env_dir/$LIMA_INSTANCE.yaml"
live_lima_yaml="$LIMA_HOME/$LIMA_INSTANCE/lima.yaml"
sched_stamp="$STATE_DIR/.schedule-plist.sha256"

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
render_template "$repo_root/templates/launchd/schedule.plist.tmpl" "$tmpdir/local.$ENV_NAME.schedule.plist"
if [ -n "${AGENTSPEED_KEY_FILE:-}" ]; then
  render_template "$repo_root/templates/launchd/agentspeed-key.plist.tmpl" "$tmpdir/local.$ENV_NAME.agentspeed-key.plist"
fi

drift=0
schedule_plist_changed=0
other_plists_changed=""

normalize_mode() {
  printf '%s' "$1" | sed 's/^0*//'
}

sha256_file() {
  /usr/bin/python3 -I - "$1" <<'PY'
import hashlib, sys
from pathlib import Path
print(hashlib.sha256(Path(sys.argv[1]).read_bytes()).hexdigest())
PY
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
  if [ "$tag" = "schedule_plist" ]; then
    schedule_plist_changed=1
  elif [ "$tag" = "plist" ]; then
    other_plists_changed="$other_plists_changed $dst"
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

printf 'Deploying environment: %s -> %s\n' "$ENV_NAME" "$STATE_DIR"

if [ "$dry_run" -eq 0 ] && [ "$diff_only" -eq 0 ]; then
  (umask 077 && mkdir -p "$STATE_DIR" && chmod 0700 "$STATE_DIR" && mkdir -p "$agents_dir")
else
  check_state_dir_mode
fi

sync_file "$env_file" "$STATE_DIR/env.sh" 0600 host
sync_file "$repo_root/host/ctl.sh" "$STATE_DIR/ctl.sh" 0700 host
sync_file "$repo_root/host/proxy-tunnel.sh" "$STATE_DIR/proxy-tunnel.sh" 0700 host
sync_file "$repo_root/host/open-claude-browser.sh" "$STATE_DIR/open-claude-browser.sh" 0700 host

domain="gui/$(id -u)"
sync_file "$tmpdir/local.$ENV_NAME.vm.plist" "$agents_dir/local.$ENV_NAME.vm.plist" 0600 plist
sync_file "$tmpdir/local.$ENV_NAME.proxy-tunnel.plist" "$agents_dir/local.$ENV_NAME.proxy-tunnel.plist" 0600 plist
sync_file "$tmpdir/local.$ENV_NAME.schedule.plist" "$agents_dir/local.$ENV_NAME.schedule.plist" 0600 schedule_plist
if [ -n "${AGENTSPEED_KEY_FILE:-}" ]; then
  sync_file "$tmpdir/local.$ENV_NAME.agentspeed-key.plist" "$agents_dir/local.$ENV_NAME.agentspeed-key.plist" 0600 plist
else
  orphan_label="local.$ENV_NAME.agentspeed-key"
  orphan_plist="$agents_dir/$orphan_label.plist"
  orphan_loaded=0
  if launchctl print "$domain/$orphan_label" >/dev/null 2>&1; then
    orphan_loaded=1
  fi
  if [ -f "$orphan_plist" ] || [ "$orphan_loaded" -eq 1 ]; then
    drift=1
    if [ "$diff_only" -eq 1 ]; then
      printf '  [drift]   orphan agentspeed-key LaunchAgent present while AGENTSPEED_KEY_FILE is empty: %s\n' "$orphan_plist"
    elif [ "$dry_run" -eq 1 ]; then
      printf '  [dry-run] would remove orphan agentspeed-key LaunchAgent: %s\n' "$orphan_plist"
    else
      if [ "$orphan_loaded" -eq 1 ]; then
        if [ "$no_reload" -eq 0 ]; then
          launchctl bootout "$domain/$orphan_label"
        else
          printf '  [notice]  --no-reload set; orphan %s left loaded until reloaded\n' "$orphan_label"
        fi
      fi
      if [ -f "$orphan_plist" ]; then
        rm -f "$orphan_plist"
        printf '  [removed] orphan agentspeed-key plist: %s\n' "$orphan_plist"
      fi
    fi
  fi
fi

check_live_lima_yaml

sched_label="local.$ENV_NAME.schedule"
sched_plist="$agents_dir/$sched_label.plist"
rendered_sched_sha=$(sha256_file "$tmpdir/local.$ENV_NAME.schedule.plist")
loaded_sched_sha=""
if [ -f "$sched_stamp" ]; then
  loaded_sched_sha=$(cat "$sched_stamp" 2>/dev/null || printf '')
fi
sched_loaded=0
if launchctl print "$domain/$sched_label" >/dev/null 2>&1; then
  sched_loaded=1
fi
sched_reload_pending=0
if [ "$schedule_plist_changed" -eq 1 ] || [ "$loaded_sched_sha" != "$rendered_sched_sha" ]; then
  sched_reload_pending=1
fi

if [ "$diff_only" -eq 1 ]; then
  if [ -f "$sched_plist" ]; then
    if [ "$sched_loaded" -eq 0 ]; then
      printf '  [drift]   LaunchAgent %s is on disk but not loaded in %s\n' "$sched_label" "$domain"
      drift=1
    elif [ "$loaded_sched_sha" != "$rendered_sched_sha" ]; then
      printf '  [drift]   LaunchAgent %s loaded stamp (%s) != disk plist (%s); run deploy without --no-reload\n' \
        "$sched_label" "${loaded_sched_sha:-none}" "$rendered_sched_sha"
      drift=1
    fi
  fi
  if [ "$drift" -eq 0 ]; then
    printf 'Zero drift for %s.\n' "$ENV_NAME"
    exit 0
  fi
  exit 1
fi

if [ "$dry_run" -eq 1 ]; then
  printf 'Dry-run complete (drift=%d, schedule_loaded=%d, schedule_reload_pending=%d).\n' \
    "$drift" "$sched_loaded" "$sched_reload_pending"
  exit 0
fi

if [ "$no_reload" -eq 0 ]; then
  if [ ! -f "$live_lima_yaml" ]; then
    printf '  [init]    live Lima instance not created yet; skipped loading %s\n' "$sched_label"
  elif [ "$sched_reload_pending" -eq 1 ] || [ "$sched_loaded" -eq 0 ]; then
    if [ "$sched_loaded" -eq 1 ]; then
      launchctl bootout "$domain/$sched_label" || true
    fi
    launchctl bootstrap "$domain" "$sched_plist"
    (umask 077 && rm -f "$sched_stamp" && printf '%s\n' "$rendered_sched_sha" >"$sched_stamp" && chmod 0600 "$sched_stamp")
    if [ "$sched_loaded" -eq 1 ]; then
      printf '  [reload]  reloaded %s\n' "$sched_label"
    else
      printf '  [load]    bootstrapped %s\n' "$sched_label"
    fi
  fi
elif [ "$sched_reload_pending" -eq 1 ]; then
  printf '  [notice]  --no-reload set; %s reload deferred (next deploy will converge)\n' "$sched_label"
fi

if [ -n "$other_plists_changed" ]; then
  printf '  [notice]  non-schedule plist(s) updated:%s (takes effect on next stop/start or manual reload)\n' "$other_plists_changed"
fi

printf 'Deploy complete for %s.\n' "$ENV_NAME"
