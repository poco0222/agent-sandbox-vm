# Product

<!-- impeccable:product-schema 1 -->

## Platform

web

## Users

Local macOS (Apple Silicon) developers and operators running isolated AI-agent Lima VZ sandboxes via `agent-sandbox-vm`. They open the dashboard from the command line (`ctl.sh dashboard` or `asvm --dashboard`, or read-only source preview via `host/status-panel.py`) during daily VM startup/shutdown, pre-flight isolation verification, troubleshooting network or timezone/locale drift, and browser fingerprint self-checks.

## Product Purpose

Provide a single-host, loopback-only local control and diagnostics dashboard (`状态面板`) for an isolated sandbox VM instance so the operator can verify fail-closed host/guest isolation at a glance without generating passive internet traffic, safely start or stop the VM and its reverse proxy tunnel, and trigger explicit on-demand public egress and guest Firefox fingerprint audits.

## Positioning

Unlike cloud infrastructure monitors or remote multi-tenant consoles, this dashboard is a zero-external-dependency, strict-CSP, single-HTML local control plane bound to `127.0.0.1` that pairs zero-egress passive local/guest inspection (23 host, tunnel, firewall, Clash, and guest boundary checks) with explicit operator-triggered active diagnostics (two-hop public egress verification with tri-timezone comparison, plus ephemeral guest Firefox FuckClaude CN-profile auditing) and fail-closed VM lifecycle control.

## Operating Context

- Launched locally via `ctl.sh dashboard`, `asvm --dashboard` (control mode with write credential in URL fragment `#write=...`), or directly from source checkout via `/usr/bin/python3 -I host/status-panel.py <state_dir>` (read-only preview mode).
- Typically used on macOS desktop monitors at **`1920×1080` (FHD)** and **`2560×1440` (QHD)** baselines (explicitly confirmed by the user: mobile layouts are out of scope for now; design for wide desktop operating clarity).
- Passive refresh (`POST /api/status`) inspects only host processes, Lima VM status, Clash controller state, and guest internals over SSH — zero public internet requests.
- Egress and Firefox probes are available when the VM is running. A credentialed control page can also run the per-instance opening egress check once when enabled. Both Firefox sampling modes require an explicit action.
- Lifecycle control (`POST /api/vm/start`, `POST /api/vm/stop`, `POST /api/operation`) requires writable mode plus a valid write credential; stopping always requires explicit secondary confirmation and cuts the reverse tunnel first.

## Capabilities and Constraints

- **Single self-contained HTML artifact**: React sources in `dashboard/` build to `host/status-panel.html`, served at `/` by `host/status-panel.py` with `__PANEL_NONCE__` and `__PANEL_MODE__` placeholder substitution.
- **Strict Content Security Policy**: `default-src 'none'; script-src 'nonce-<nonce>'; style-src 'nonce-<nonce>'; img-src data:; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'`. No external fonts, stylesheets, scripts, or images; no inline `style="..."` or inline event handlers; system font stacks only; inline SVG allowed only as DOM elements without inline `style` attributes.
- **Test & Security Invariants**: Served HTML must contain `"状态面板"` and `<script nonce="__PANEL_NONCE__">`; all untrusted data rendered as React text or safe DOM elements (never raw HTML interpolation); zero secrets or personal instance details committed to the repository.
- **Four Functional Domains to Preserve Completely**:
  1. **VM / Orca Lifecycle Control**: Start VM (with reverse tunnel), Stop VM (with inline secondary confirmation and Escape/Cancel focus return), live elapsed progress tracking (`activeOperation` / `externalLock` polling via `/api/operation`), dismissible operation failure banner with re-verified status summary, and read-only vs missing-credential mode badges.
  2. **23 Passive Diagnostic Checks across 3 Groups**:
     - 运行与连接 (6): `vm`, `vm_agent`, `orca`, `orca-serve.service`, `orca_usage`, `browser`
     - 网络与隔离 (9): `host_proxy`, `tunnel_agent`, `tunnel_listener`, `firewall`, `nftables.service`, `systemd-networkd.service`, `mihomo.service`, `clash_rules`, `clash_connections`
     - 客机环境与边界 (8): `guest_tz`, `guest_locale`, `dns_isolation`, `ipv6_isolation`, `systemd_hardening`, `claude_env_hygiene`, `mount_boundary`, `guest_fonts` (observation-only, excluded from isolation pass/fail gate)
  3. **On-Demand Public Egress Sampling**: Triggered via `/api/egress`; compares actual vs expected IP and timezone, displays region and ASN/Org, computes tri-timezone consistency (expected vs guest vs egress), shows IP purity status, and tracks staleness across route/generation changes.
  4. **On-Demand Guest Firefox Environment Audit (FuckClaude Reference)**: Triggered via `/api/firefox-audit` (local-only) or `/api/firefox-audit-stun` (with Google STUN); displays 0–100 reference score and risk band (or incomplete/local-only state), coverage, UDP-blocked badge, browser-vs-expected timezone match, 10 weighted signals (marking `timezone` as `Claude 实测`), 4 unweighted automation checks, WebGL/screen/platform device observation, and stale-state warning across VM/browser session changes.

## Brand Commitments

- Primary UI language is Simplified Chinese (`zh-CN`), with technical identifiers (systemd units, IANA timezones, IP/ASN, locale strings, `FuckClaude` reference attribution) kept accurate in English/monospace.
- Honest, calm, technical precision: never conflate heuristic Firefox audit scores with official platform risk decisions or host/guest firewall isolation verdicts.

## Evidence on Hand

- Existing implementation in `host/status-panel.html`, server contract in `host/status-panel.py`, audit scorer in `host/guest-firefox-audit.py`, and test suite in `tests/test_suite.py`.
- The panel bundles its Earth texture, Firefox icon, and Dario illustrations locally, with origin information in `dashboard/assets/NOTICE`. Acceptance captures use synthetic local fixtures (`sandbox-demo`, RFC 5737 TEST-NET IPs `203.0.113.x` / `198.51.100.x`) without exposing personal instances.

## Product Principles

1. **Zero-surprise fail-closed clarity**: Broken, unknown, stale, or stopped states surface immediately above healthy noise; never hide an isolation breach behind a green badge or collapsed scroll depth.
2. **Explicit traffic boundaries**: Passive local inspection is visually and structurally distinct from active on-demand probes (`egress`, `firefox local`, `firefox STUN`) and destructive lifecycle actions (`停止 VM`).
3. **Prioritize the daily checks**: Public egress and Firefox sampling share the first viewport. Passive checks begin collapsed, with direct access to abnormal evidence and full reports.
4. **Honest provenance**: Every check exposes its measured value, expected invariant, source, and timestamp; heuristic scores clearly state their scope and limitations.

## Accessibility & Inclusion

- Keyboard navigable controls, visible focus rings, proper semantic landmarks and ARIA regions, `Escape` cancellation on destructive confirmation, and `prefers-reduced-motion` support. *(Inferred from existing panel implementation and web accessibility baseline.)*
