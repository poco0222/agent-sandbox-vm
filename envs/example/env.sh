# Example profile for adding another isolated agent sandbox VM.
# Copy to envs/<env-name>/env.sh + envs/<env-name>/<env-name>.yaml and assign unique ports.

ENV_NAME="example-sandbox"
STATE_DIR="$HOME/DevTools/state/example-sandbox-vm"
LIMA_BIN="$HOME/DevTools/containers/lima/current/bin/limactl"
LIMA_HOME="$HOME/.lima"
LIMA_INSTANCE="example-sandbox"
SSH_HOST="lima-example-sandbox"
ORCA_ENV="example-vm"
GUEST_USER="reviewer"
GUEST_UID="1000"

# Assign non-overlapping loopback ports for each VM instance
SSH_LOCAL_PORT="16723"
ORCA_PORT="16769"
HOST_PROXY_PORT="7897"
VM_TUNNEL_PORT="17898"
BROWSER_VNC_PORT="16081"

# Optional absolute path to install the asvm command for this instance
ASVM_COMMAND_PATH=""

# Target egress identity (IP & timezone verified by browser/egress checks)
EGRESS_IP="203.0.113.10"
EGRESS_TZ="America/Los_Angeles"

# Set to "fuckclaude" to query its public IP reputation API from the VM during Dashboard egress checks.
DASHBOARD_IP_REPUTATION_SOURCE=""

# Optional AgentSpeed SSH private key filename inside STATE_DIR (empty = do not install LaunchAgent)
AGENTSPEED_KEY_FILE=""
