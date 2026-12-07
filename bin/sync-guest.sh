#!/bin/sh
set -eu

# Pull non-secret guest scripts/units from a RUNNING sandbox VM into templates/guest/<env>/
# (read-only on the guest; refuses symlinks; stages & secret-scans in a temp dir before updating the working tree).
# Refuses to wake a stopped VM (safe during blackout windows) and never reads credentials or /etc/mihomo/config.yaml.

repo_root="$(cd -- "$(dirname -- "$0")/.." && pwd)"

if [ "$#" -ne 1 ]; then
  printf '%s\n' "Usage: $0 <env-name>" >&2
  exit 64
fi

env_arg="$1"
env_file="$repo_root/envs/$env_arg/env.sh"
if [ ! -f "$env_file" ]; then
  printf 'Environment profile not found: %s\n' "$env_file" >&2
  exit 1
fi

/usr/bin/env -i HOME="$HOME" /bin/sh -eu -c '
  . "$1"
  for var in ENV_NAME LIMA_BIN LIMA_HOME LIMA_INSTANCE SSH_HOST GUEST_USER; do
    eval "val=\${$var:-}"
    if [ -z "$val" ]; then
      printf "%s required in %s\n" "$var" "$1" >&2
      exit 1
    fi
  done
' _ "$env_file"
unset ENV_NAME LIMA_BIN LIMA_HOME LIMA_INSTANCE SSH_HOST GUEST_USER
. "$env_file"

if ! state=$(LIMA_HOME="$LIMA_HOME" "$LIMA_BIN" list --format '{{.Status}}' "$LIMA_INSTANCE"); then
  printf 'Failed to query Lima instance status for %s.\n' "$LIMA_INSTANCE" >&2
  exit 1
fi
if [ "$state" != Running ]; then
  printf 'VM %s is %s (refusing to wake VM). Run again during its open window.\n' "$LIMA_INSTANCE" "${state:-unavailable}" >&2
  exit 1
fi

ssh_config="$LIMA_HOME/$LIMA_INSTANCE/ssh.config"
out_dir="$repo_root/templates/guest/$ENV_NAME"
tmpdir="$(mktemp -d "${TMPDIR:-/tmp}/agent-sandbox-guest-sync.XXXXXX")"
trap 'rm -rf "$tmpdir"' EXIT

pull_file() {
  remote_path="$1"
  local_name="$2"
  as_user="$3"
  # Reject symlinks and non-regular files on the guest before reading
  read_cmd="test -f '$remote_path' && test ! -L '$remote_path' && cat '$remote_path'"
  if [ "$as_user" = root ]; then
    cmd="sudo -n sh -c \"$read_cmd\""
  else
    cmd="sudo -n -u '$as_user' -H -- sh -c \"$read_cmd\""
  fi
  /usr/bin/ssh -nT -F "$ssh_config" -S none -o ControlMaster=no -o BatchMode=yes -o ConnectTimeout=5 \
    "$SSH_HOST" "$cmd" >"$tmpdir/$local_name"
  printf '  [staged] %s\n' "$remote_path"
}

printf 'Pulling non-secret guest assets from %s...\n' "$LIMA_INSTANCE"
pull_file "/home/$GUEST_USER/.local/bin/claude-browser-session.sh" "claude-browser-session.sh" "$GUEST_USER"
pull_file "/home/$GUEST_USER/.config/systemd/user/orca-serve.service" "orca-serve.service" "$GUEST_USER"
pull_file "/usr/local/sbin/mount-agentspeed-claude-projects.sh" "mount-agentspeed-claude-projects.sh" root
pull_file "/etc/systemd/system/agentspeed-claude-projects.service" "agentspeed-claude-projects.service" root
pull_file "/usr/local/bin/agentspeed-nnp-exec" "agentspeed-nnp-exec" root
pull_file "/etc/ssh/sshd_config.d/90-agentspeed.conf" "90-agentspeed.conf" root

# Verify staged files are UTF-8 text with zero secret patterns before touching working tree
/usr/bin/python3 -I - "$tmpdir" <<'PY'
from pathlib import Path
import re, sys

stage = Path(sys.argv[1])
key_names = r"(?:password|secret|token|private[-_]?key|pre[-_]?shared[-_]?key|api[-_]?key|auth[-_]?token|access[-_]?token)"
pats = [
    re.compile(r"BEGIN (?:OPENSSH |RSA |EC |)PRIVATE KEY"),
    re.compile(r"\bsk-ant-[A-Za-z0-9_-]{10,}"),
    re.compile(r"\bBearer\s+[A-Za-z0-9._-]{20,}"),
    re.compile(rf"^\s*(?:-\s+)?['\"]?{key_names}['\"]?\s*:\s*['\"]?(?!\{{)[A-Za-z0-9+/=._-]{{8,}}", re.I | re.M),
    re.compile(rf"^\s*(?:-\s+)?['\"]?{key_names}['\"]?\s*:\s*[|>][+-0-9]*[ \t]*(?:#[^\n]*)?\r?\n(?:[ \t]*\r?\n)*[ \t]+\S+", re.I | re.M),
    re.compile(rf'"{key_names}"\s*:\s*"(?!\{{)[^"]{{8,}}"', re.I),
]
for p in sorted(stage.iterdir()):
    raw = p.read_bytes()
    assert raw, f"Empty file staged: {p.name}"
    assert b"\x00" not in raw, f"Binary NUL detected in staged file: {p.name}"
    text = raw.decode("utf-8")
    for pat in pats:
        assert not pat.search(text), f"Secret pattern {pat.pattern!r} matched in staged {p.name}"
PY

mkdir -p "$out_dir"
for name in claude-browser-session.sh orca-serve.service mount-agentspeed-claude-projects.sh agentspeed-claude-projects.service agentspeed-nnp-exec 90-agentspeed.conf; do
  mv -f "$tmpdir/$name" "$out_dir/$name"
done
chmod 0755 "$out_dir/claude-browser-session.sh" "$out_dir/mount-agentspeed-claude-projects.sh" "$out_dir/agentspeed-nnp-exec"
chmod 0644 "$out_dir/orca-serve.service" "$out_dir/agentspeed-claude-projects.service" "$out_dir/90-agentspeed.conf"
printf 'Synced 6 guest files into %s. Review `git diff` and run `python3 tests/test_suite.py`.\n' "$out_dir"
