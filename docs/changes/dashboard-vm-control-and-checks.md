# Change Record: Dashboard VM Lifecycle Control + Claude-Cage / FuckClaude Checks

- **Status**: Independent verification approved the change. The local VM deployment showed zero drift.
- **Baseline HEAD**: `1e5da95cbbe068b8f8e50d79618ad2285410a198`
- **Tier**: High-risk / Heavy (mutating local control plane, fail-closed VM stop ordering, cross-process locking, guest browser diagnostic callback)
- **Family Separation Plan (strictly adhering to `AGENTS.md` No-Claude rule)**:
  - **Joint Shape**: Neon (`antigravity`) + Astra (`codex`, `gpt-6.2-astra` `xhigh`); Claude skipped per repo `AGENTS.md` ban.
  - **Builder Family**: `antigravity` ONLY (`Hydrogen`, `gemini-4-hydrogen-xhigh`, 2 non-overlapping parallel workers: Backend/Control-Plane + Frontend UI/Docs).
  - **Independent Verifier Family**: `codex` ONLY (fresh read-only `Astra`, `gpt-6.2-astra` `xhigh`, zero implementation authorship).

## Approved User Decisions
1. **Source preview stays read-only**: Only panels launched from their deployed `STATE_DIR` (`HOST_FILES.resolve() == state_dir.resolve()`) allow VM start/stop; source-workspace preview remains read-only. Stop requires inline confirmation; in-flight actions continue if the browser tab closes.
2. **Real Guest Firefox Audit + optional public STUN**: Opens a guest-loopback diagnostic page in Firefox. The control panel can start a temporary Firefox after an egress check and close it after sampling. Existing sessions stay open. Local sampling uses `iceServers: []`; the secondary button opts into public STUN for the full score.
3. **Zero new external secrets / probes in v1**: Reuse `ipinfo.io/json` for country/region/city/ASN metadata (keeping `egress_gate()` `actual == expected` intact) and explicitly show IP purity as unconfigured/not evaluated. No ProxyCheck/AbuseIPDB keys, no extra third-party IP echo fallback, no active link-local/host-port network drills in v1.

## File Ownership (Build Phase, Zero Overlap)
- **Hydrogen-Backend** (`antigravity` / `gemini-4-hydrogen-xhigh`):
  - `.gitignore`
  - `host/ctl.sh`
  - `host/open-claude-browser.sh`
  - `host/guest-firefox-audit.py` (new)
  - `host/status-panel.py`
  - `bin/deploy.sh`
  - `tests/test_suite.py`
- **Hydrogen-Frontend** (`antigravity` / `gemini-4-hydrogen-xhigh`):
  - `host/status-panel.html`
  - `README.md`

## Frozen API & Data Contract

### Security & Write Capability
- Bind strictly to `127.0.0.1:0`.
- `GET /`: requires exact `Host == [host]`. Injects `__PANEL_NONCE__` and `__PANEL_MODE__` (`"control"` when `writable`, `"readonly"` otherwise). NEVER contains the write token.
- All `POST /api/*`: require exact `Host == [host]`, `Origin == [origin]`, `X-Panel-Nonce == [nonce]`, empty body (`Content-Length` in `(None, ["0"])` and no `Transfer-Encoding`).
- `POST /api/vm/start` and `POST /api/vm/stop`:
  - Require `writable == True` (else `403 {"error": "read_only"}`).
  - Require exact `X-Panel-Write-Token` matching startup `write_token` via `secrets.compare_digest` (else `403 {"error": "write_forbidden"}`).
  - Startup URL delivery: stdout line 1 is ALWAYS plain `http://127.0.0.1:<port>` (no token in stdout/logs). When `writable` and opening browser, `/usr/bin/open` opens `http://127.0.0.1:<port>/#write=<token>`. When `writable` and `--no-open`, optional `--write-token-file <path>` (mode `0600`, `O_NOFOLLOW`) writes token for callers/tests, and if stdout is a tty, prints the fragment URL to `/dev/tty`.
  - Frontend reads `#write=<token>` from `location.hash`, stores it in `sessionStorage` (tab-scoped, cleared when tab closes), and immediately removes the hash via `history.replaceState(null, "", "/")`. If missing, UI degrades to read-only notice even in `control` mode.

### Endpoints
1. `POST /api/status`:
   - Read-only; does NOT acquire VM lifecycle write lock.
   - Returns `{ environment, checked_at, panel: { writable, mode, generation }, operation, external_lock, checks }`.
   - Keeps all 15 existing check keys (`vm`, `vm_agent`, `orca`, `orca-serve.service`, `orca_usage`, `browser`, `host_proxy`, `tunnel_agent`, `tunnel_listener`, `firewall`, `nftables.service`, `systemd-networkd.service`, `mihomo.service`, `clash_rules`, `clash_connections`).
   - Adds 8 passive guest isolation/hygiene check keys (`not_run` when VM is stopped):
     - `guest_tz`: `{ status, value, expected_tz, system_tz, localtime_target, reviewer_tz, browser_script_tz, expected_offset, system_offset, reviewer_offset }`
     - `guest_locale`: `{ status, value, lang, lc_all, generated, loadable }`
     - `dns_isolation`: `{ status, value, nameservers, resolved_state }`
     - `ipv6_isolation`: `{ status, value, sysctl_disabled, global_addrs, default_routes }`
     - `systemd_hardening`: `{ status, value, nftables_persist, networkd_requires_nftables }`
     - `claude_env_hygiene`: `{ status, value, anthropic_base_url_present, proxy_vars_present }` (names ONLY, never values)
     - `mount_boundary`: `{ status, value, configured_count, mounted_count, unexpected_rw, missing, extra }` (compared against `$LIMA_HOME/$LIMA_INSTANCE/lima.yaml`)
     - `guest_fonts`: `{ status ("info"|"unknown"|"not_run"), value, sc_hits, tc_hits, vendor_hits }` (OS `fc-list` observation only, never fails isolation)
   - `firewall` retains existing status/value and adds `note: "rules_only_no_fault_drill"`.
   - `browser` adds optional `invocation_id` when active.
2. `POST /api/vm/start` and `POST /api/vm/stop`:
   - Returns `202 { operation, generation }` immediately; runs `STATE_DIR/ctl.sh vm-start|vm-stop` asynchronously in its own process group while holding cross-process `$STATE_DIR/.vm-lifecycle.lock` (`flock`) for the child's entire lifetime (shared with CLI `ctl.sh vm-start|vm-stop`).
   - Returns `409 { error: "operation_in_progress", operation, external_lock }` if another panel/tab/CLI lifecycle operation is active.
   - On `Ctrl+C`, server stops accepting new requests and waits for in-flight `vm-stop` cleanup before exiting.
   - Inside `ctl.sh vm-stop`, `tunnel_stop` ALWAYS runs first, `limactl stop` has a bounded timeout so `launchctl bootout` still runs if `limactl stop` hangs, and exit code still propagates any failure.
3. `POST /api/operation`:
   - Lightweight poll returning `200 { generation, operation, external_lock }`.
   - `operation`: `{ id, action ("vm_start"|"vm_stop"), state ("running"|"succeeded"|"failed"), started_at, finished_at, elapsed_sec, exit_code, error }` or `null`.
   - Fixed error codes: `start_timeout`, `tunnel_timeout`, `start_failed`, `stop_failed`, `operation_in_progress`, `lock_unavailable`.
4. `POST /api/egress`:
   - Rejects `409 {"error": "operation_in_progress"}` during VM lifecycle transition, `409 {"error": "busy"}` during another diagnostic probe.
   - Calls `open-claude-browser.sh --egress-json`.
   - Preserves `actual = { ip, timezone }` and `expected = { ip, timezone }` for `egress_gate()`.
   - Adds `meta: { country, region, city, org }` (type/length validated), `purity`, `checked_at`, `generation`. With `DASHBOARD_IP_REPUTATION_SOURCE=fuckclaude`, the guest calls the original site's `/api/ip`. A matching IP and a valid score produce `purity: { status: "scored", source: "fuckclaude", score, band, partial, sources }`. Matching responses retain per-sample statuses for the reputation sources (`proxycheck`, `abuseipdb`) and the geography/ASN fallback (`ipwho`), including when the score is null. An upstream failure yields `unavailable` with a reason. A disabled or skipped query yields `not_evaluated` with a reason.
5. `POST /api/firefox-audit` (local `iceServers: []`) and `POST /api/firefox-audit-stun` (STUN `stun:stun.l.google.com:19302`):
   - Rejects `409 {"error": "operation_in_progress"}` during VM transition, `409 {"error": "busy"}` during another diagnostic probe.
   - Runs `host/guest-firefox-audit.py` (supports `--mode local|stun`).
   - A stopped VM returns `vm_not_running`. For an idle Firefox, a deployed panel with a valid write token can request `--start-if-needed`. The host first runs the existing egress check. Read-only clients receive `browser_not_running`.
   - The ephemeral IPv4-loopback collector opens its diagnostic page via `claude-browser-session.sh audit-open`. It checks the session's `InvocationID` before returning. A temporary session holds the profile lock and closes on completion, timeout or collector disconnect. Its result carries `temporary_session: true` and remains visible after cleanup.
   - Computes `FuckClaude` (`LinXiaoTao/FuckClaude@14df45a`, MIT) 10 weighted CN signals (`Math.round`-equivalent half-up rounding, `>= 0.25` hit threshold) + 4 unweighted `env_checks` (`webdriver`, `headless-ua`, `chrome-object`, `notification-permission`) + `device` (`platform`, `screen`, `dpr`, `webgl_renderer`, `renderer_class`).
   - **Honesty invariant**: `score` and `band` are `null` unless `mode == "stun"` AND all 10 signals validly measured (`coverage.complete == true`). Local mode returns `coverage: { measured: 9, total: 10, complete: false, note: "webrtc_local_only" }`. Per user-approved live-VM calibration (since `nftables` silently drops outbound `tun0` UDP), `mode == "stun"` with 0 leaked IPs and STUN timeout/UDP-blocked error (`stun_timeout_no_ip` / `stun_blocked_no_ip`) scores `0.0` (matching upstream `FuckClaude`) with `coverage.note = "complete_udp_blocked"`; STUN timeout/error WITH any local/host IP exposure (`stun_timeout_with_local_ip` / `stun_error_with_local_ip`), `api_unavailable`/`error`, and missing signals stay `status: "unknown"` with `score: null`.

## Verification & Authorship Ledger

### Authorship Separation (`AGENTS.md` No-Claude Policy)
- **Joint Shape**: Neon (`antigravity`) + Astra (`codex`, `gpt-6.2-astra` `xhigh`); Claude excluded per repo `AGENTS.md`.
- **Implementation Authors (`antigravity` family ONLY)**:
  - `Hydrogen-Backend` (`gemini-4-hydrogen-xhigh`): `.gitignore`, `host/ctl.sh`, `host/open-claude-browser.sh`, `host/guest-firefox-audit.py`, `host/status-panel.py`, `bin/deploy.sh`, `tests/test_suite.py`.
  - `Hydrogen-Frontend` (`gemini-4-hydrogen-xhigh`): `host/status-panel.html`, `README.md`.
- **Independent Read-Only Verifier (`codex` family ONLY, 0 implementation authorship)**:
  - Fresh read-only `Astra` (`gpt-6.2-astra` `xhigh`) approved the initial change, blocked the post-calibration candidate, and approved the correction.

### Verification Results
- **RAN-PASS** — `python3 tests/test_suite.py` (16/16 isolated suites, run both directly by coordinator and independently by Astra under macOS `sandbox-exec` denying real SSH/launchctl/open/protected state paths).
- **RAN-PASS** — `./bin/deploy.sh --dry-run example` (confirms `guest-firefox-audit.py` mode `0600`, `status-panel.py`/`html` mode `0600`, zero `__pycache__`, `limactl validate` OK).
- **RAN-PASS** — `node --check -` on inline `<script>` in `host/status-panel.html` and rendered guest audit JS.
- **RAN-PASS** — `git diff --check HEAD` and pre/post verify SHA-256 integrity across all 10 candidate files and `.git/index`.
- **RAN-PASS** — Orca embedded browser verification (coordinator-run against isolated mock deployed `status-panel.py` before Round 1/2 backend/UI refinements): verified `#write=` fragment stripped from `location.href`, zero console errors, egress region/ASN/3-way TZ/unconfigured purity, local (`9/10`, no full score) & STUN (`10/10`, `2/100`) Firefox audit views, Stop VM inline confirmation + async progress + stale invalidation + Start VM, desktop & 390px narrow screenshots. (Not re-run after Round 2/3 stale-initial-load UI patch; Astra verified the Round 3 JS refresh/card rendering in Node.)
- **RAN-PASS** — Post-React smoke test in Orca’s embedded browser with the deployed panel server and synthetic mock collectors. The control link removed `#write=` and showed `本机控制`. Both cards and Dario rendered in the 1440 × 900 first viewport. All 23 checks started collapsed across three groups. Verified the filter and evidence sheet, manual and on-open egress with region, ASN, three-way timezone, purity and source details, Firefox STUN and local report views, and the stop confirmation, Escape focus return, elapsed progress and restart. Source preview hid power controls and skipped automatic egress while allowing a manual probe. Orca captured zero console errors. The task tab and both mock servers were closed.
- **RAN-PASS (Round 4 Independent Verify — `APPROVE`)** — Independent `python3 -IB -` fault replay under `/usr/bin/sandbox-exec` injecting simultaneous `ENOSPC` on both `.vm-lifecycle.lock` epoch writes and flushing buffered `stderr`:
  - CLI `ctl.sh vm-stop`: removed `.tunnel-enabled`, cut tunnel, stopped Lima, unloaded VM LaunchAgent in order, released lock immediately, and exited `1`.
  - Panel `POST /api/vm/stop`: returned `202`, completed ordered cleanup, reported `state=failed`, `exit_code=1`, `error=stop_failed`, released lock, and exited `0` on `SIGTERM`.
  - Verified tracked binary diff digest against HEAD `1e5da95cbbe068b8f8e50d79618ad2285410a198`: `21c8b6dcb72766a0f9f67ba4b547e311bbc6e3bbe9fc6db1499bb9b88688a7ea`.
- **RAN-FAIL (Post-Calibration Focused Verify — `BLOCK`)** — All 16 suites & UI checks passed, but independent execution of guest JS reproduced that a rejected `createOffer()` or `setLocalDescription()` called `finish(false)` with `state="ok"`, `gathering_state="new"`, `timed_out=false`, which `score_observation()` misclassified as `stun_timeout_no_ip` (`10/10`, `2/100`, `complete_udp_blocked`).
- **RAN-PASS (Final Targeted Re-Verify — `APPROVE`)** — Independently replayed rejected `createOffer()` and `setLocalDescription()` in candidate guest JS + host scorer + 10 scorer controls + all 16 suites under macOS `sandbox-exec`: both rejections closed `pc`, cancelled timer, emitted `webrtc_setup_failed`, and kept WebRTC `unknown` (`9/10`, `score=None`, `band=None`), while both approved zero-IP STUN cases scored `2/100` (`complete_udp_blocked`).
- **RAN-PASS (Local Deploy)** — Ran `./bin/deploy.sh <env>` for the local VM. The subsequent `./bin/deploy.sh --diff <env>` reported zero drift.

### Non-Blocking Observations (from Round 3 Verify)
1. Post-`SIGKILL` process-group wait in `host/status-panel.py:755–761` and `host/ctl.sh:1403–1409` is bounded to 1s (passed all TERM-ignoring child tests; unconditional wait would hang on uninterruptible D-state processes).
2. `parse_lima_mounts()` conservatively returns `unknown` for unquoted mount paths containing `&` (e.g. unquoted `R&D`), while quoted `"R&D"` passes.
