#!/bin/sh
set -eu
state_dir="$(cd -- "$(dirname -- "$0")" && pwd)"
tunnel_flag="$state_dir/.tunnel-enabled"

# Fail-closed: any exit prior to `exec ssh` (missing/incomplete env.sh, etc.)
# clears .tunnel-enabled so launchd KeepAlive.PathState does not crash-loop.
trap 'rm -f "$tunnel_flag"' EXIT

env_file="$state_dir/env.sh"
if [ ! -f "$env_file" ]; then
  printf 'Missing required environment config: %s\n' "$env_file" >&2
  exit 1
fi
unset ASVM_CLIENT LANDING_IP LANDING_PORT FIRST_HOP_SHA256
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

if [ "${ASVM_CLIENT+x}" ]; then
  for req in ASVM_CLIENT LANDING_IP LANDING_PORT FIRST_HOP_SHA256; do
    require_var "$req"
  done
  [ -r "$state_dir/status-panel.py" ] || exit 1
  export ASVM_CLIENT LANDING_IP LANDING_PORT FIRST_HOP_SHA256 HOST_PROXY_PORT
  export LIMA_HOME LIMA_INSTANCE SSH_HOST VM_TUNNEL_PORT
  exec /usr/bin/python3 -I "$state_dir/status-panel.py" --client tunnel
fi

trap - EXIT
exec /usr/bin/ssh -F "$LIMA_HOME/$LIMA_INSTANCE/ssh.config" -N -S none \
  -o ControlMaster=no -o ExitOnForwardFailure=yes -o ServerAliveInterval=15 \
  -o ServerAliveCountMax=3 -o BatchMode=yes \
  -R "127.0.0.1:$VM_TUNNEL_PORT:127.0.0.1:$HOST_PROXY_PORT" "$SSH_HOST"
