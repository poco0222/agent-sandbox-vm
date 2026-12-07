#!/bin/sh
set -eu
state_dir="$(cd -- "$(dirname -- "$0")" && pwd)"
tunnel_flag="$state_dir/.tunnel-enabled"

# Fail-closed: any exit prior to `exec ssh` (missing/incomplete env.sh, blackout gate denial, etc.)
# clears .tunnel-enabled so launchd KeepAlive.PathState does not crash-loop.
trap 'rm -f "$tunnel_flag"' EXIT

env_file="$state_dir/env.sh"
if [ ! -f "$env_file" ]; then
  printf 'Missing required environment config: %s\n' "$env_file" >&2
  exit 1
fi
. "$env_file"

require_var() {
  eval "val=\${$1:-}"
  if [ -z "$val" ]; then
    rm -f "$tunnel_flag"
    printf '%s required in %s\n' "$1" "$env_file" >&2
    exit 1
  fi
}

for req in LIMA_HOME LIMA_INSTANCE SSH_HOST HOST_PROXY_PORT VM_TUNNEL_PORT; do
  require_var "$req"
done

if ! "$state_dir/ctl.sh" schedule-gate --quiet; then
  exit 0
fi

trap - EXIT
exec /usr/bin/ssh -F "$LIMA_HOME/$LIMA_INSTANCE/ssh.config" -N -S none \
  -o ControlMaster=no -o ExitOnForwardFailure=yes -o ServerAliveInterval=15 \
  -o ServerAliveCountMax=3 -o BatchMode=yes \
  -R "127.0.0.1:$VM_TUNNEL_PORT:127.0.0.1:$HOST_PROXY_PORT" "$SSH_HOST"
