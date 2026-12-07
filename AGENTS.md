# Repository Guidelines (`agent-sandbox-vm`)

## Security & Secret Boundaries
- **Never commit secrets, personal instances, or runtime state**: Personal environment configs (`/envs/*` other than `envs/example/`), personal verification ledgers (`docs/*-verification.md`), SSH private keys (`*_ed25519*`), OAuth credentials, `mihomo*.yaml`, `sing-box*.json`, `mihomo/`, `sing-box/`, Clash Verge profiles, `.tunnel-enabled`, `.schedule-override`, `.schedule-plist.sha256`, `schedule.log`, `baseline.json`, `*.tmp`, `diffdisk`/`basedisk`, or binary archives (`*.tar.gz`, `*.gz`) stay strictly outside Git in local ignored paths, `~/DevTools/state/<env>/`, or inside the VM.
- **Single source of truth**: Keep local verification ledgers in `docs/<env>-verification.md` (gitignored) and local instance YAML in `envs/<env>/<instance>.yaml` (gitignored); do not keep unmanaged copies of `verification.md` or `<instance>.yaml` inside `~/DevTools/state/<env>/`.
- **Blackout window respect**: Do not wake a stopped VM during its configured `EGRESS_TZ` blackout window (`00:00–08:00`) unless the user explicitly authorizes an override. `bin/sync-guest.sh` is read-only on the guest and refuses to start a stopped VM.
- **Fail-closed invariants** (enforced by `tests/test_suite.py`):
  - `host/*.sh` MUST require `env.sh` and required instance variables (never fall back silently to a hardcoded instance);
  - `vm.plist` MUST keep `RunAtLoad=false` and `KeepAlive=false`;
  - `proxy-tunnel.plist` MUST keep `RunAtLoad=false` and `KeepAlive.PathState` bound to `.tunnel-enabled`;
  - `proxy-tunnel.sh` MUST check `ctl.sh schedule-gate --quiet` before `exec ssh -R` and remove stale `.tunnel-enabled` on denial;
  - `ctl.sh vm-stop` MUST cut `tunnel_stop` first and continue remaining cleanup even if `limactl stop` or `vm_state` fails.
- **Existing VM firewall updates**: `envs/<env>/<instance>.yaml` skips overwriting `/etc/nftables.conf` once `claude_egress` exists; changing nftables rules on an existing VM requires explicit guest `/etc/nftables.conf` update + `nft -c -f` + `nft -f` during an open window.

## Verification Before Committing or Deploying
1. Run `python3 tests/test_suite.py` (shell syntax, Lima YAML validation, rendered LaunchAgent `plistlib` invariants, DST/blackout/override/missing-env/`vm-stop`-failure tests, Clash first-hop mock tests, env↔YAML↔guest consistency, and secret-leak scan).
2. Run `./bin/deploy.sh --diff <env>` before deploying to inspect content, permission, LaunchAgent load state, and real `~/.lima/<inst>/lima.yaml` drift.
3. After deploying, verify zero drift with `./bin/deploy.sh --diff <env>` and check `<state_dir>/ctl.sh schedule-status`.
