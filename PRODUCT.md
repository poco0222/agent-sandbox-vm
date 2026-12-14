# Product

<!-- impeccable:product-schema 1 -->

## Platform

web

## Users

People with an Apple Silicon Mac who want to run Claude Code using the setup tested by the project author.

## Product Purpose

Choose a Lima VM or a dedicated environment on the current Mac. Pick a first hop from Clash Verge or paste a VPS link, then paste the landing VPS link. The page measures the public exit before the user starts deployment. Show the current task and any action the user needs to take. When the environment is ready, offer one-click launch in a new macOS Terminal window, with a copyable command and dedicated browser sign-in instructions.

## Positioning

The main screen helps people deploy and start Claude Code. It shows the measured exit IP, region, timezone and any local issues. The VM overview groups local checks under connectivity, isolation, system environment and Claude Code. Complete diagnostics and maintenance remain available on demand. The console and standalone panel share a self-contained HTML file served on loopback with a strict content security policy.

## Operating Context

- The host page opens setup when no managed environment exists, including on a Mac with only a read-only NY installation. Otherwise it shows the managed environment or an unfinished deployment. Host deployment is available through the web console only. It avoids known resource conflicts with older installations and leaves their files and commands in place. Current offline diagnostics are separate from deployment history and user-triggered network checks. A new environment gets its own Claude account directory, Chrome profile, dedicated listener and launchers. Host applications retain the current macOS user's permissions.
- Host and VM deployment run preflight automatically on a single deployment action. Both forms accept a Clash node or a separately configured VPS for the first hop. Each VPS accepts a pasted proxy link, manual entry or a single-node file. A local Clash profile can carry the rules without a subscription. Once both nodes are specified, the form automatically resolves the endpoint via the selected first hop and measures public IPv4, location and timezone over both hops. Deployment rechecks the address and timezone before issuing a plan. The host installer generates a profile-scoped merge with a dedicated listener and protections against direct access. Each host application download and any disruptive network change requires a separate, clearly named action after the impact is shown. Resuming runs a fresh preflight. Publication requires exit verification. The optional system link handler has a separate preview, confirmation, read-back and restore action. Operators sign in directly with Claude Code.

- The home page discovers existing VMs before checking subscriptions. It opens a single VM directly. If several legacy environments exist, the user chooses one for this tab. The page never chooses by list order. The Web console is the only deployment experience. The installed launcher exposes only `asvm` and the local summary `asvm status`. The detached console reuses a private per-user socket and exits after 15 idle minutes without active work. A successful deployment opens the local status of the deployed environment in the same tab. Terminal launch requires an explicit action. The authenticated console resolves the managed launcher locally and never accepts a shell command, path or argument list. A managed host starts in its own workspace with the current user’s permissions. Read-only hosts and standalone panels have no launch action. VM launch requires a running guest, successful preflight and a fresh exit check.
- The control link carries its credential in a URL fragment. The console requires it for all API access. The standalone panel keeps its read-only view for visitors without that credential and for source previews.
- Typically used on macOS desktop monitors at **`1920×1080` (FHD)** and **`2560×1440` (QHD)** baselines (explicitly confirmed by the user: mobile layouts are out of scope for now; design for wide desktop operating clarity).
- Passive refresh (`POST /api/status`) inspects only host processes, Lima VM status, Clash controller state, and guest internals over SSH — zero public internet requests.
- Egress and Firefox probes are available when the VM is running. Home stays passive. The standalone control page can run the opening egress check once when enabled. Both Firefox sampling modes require an explicit action.
- Lifecycle control (`POST /api/vm/start`, `POST /api/vm/stop`, `POST /api/operation`) requires writable mode plus a valid write credential; stopping always requires explicit secondary confirmation and cuts the reverse tunnel first.

## First use and verification

The cleanup page runs a local check without requiring deployment or a subscription. The navigation menu links to this optional utility alongside project updates. It reports known application, directory and configuration categories. The launcher passes just two presence flags from the invoking process. The console scans common shell files for literal assignment names without executing them. Dynamic imports, IDE injection, login items and Keychain state require personal review.

The recommended path creates a separate environment while preserving existing data. VM creation has no host cleanup prerequisite. Optional changes cover two specific legacy caches or one managed host's dedicated Chrome profile and cache-only command data. Each change requires a fresh scan, a scoped preview and separate confirmation. A private journal supports interrupted moves and explicit recovery. Conflicting new data blocks automatic restore. A reset never establishes logout.

Both status pages show the main local checks and any exceptions without expanding a group. The VM overview offers a single confirmed check with inline progress. The exit sample, the last check’s results and the four local status groups open in read-only dialogs. Recovery actions stay on the overview. The exit card also supports a separate sample without opening Firefox. Host diagnostics remain under More. Unfinished deployments still offer recovery directly. The exit summary shows the IP, region, timezone, source and timestamp when available. Opening or refreshing a status page never initiates a public probe. The separate host exit action can request location explicitly via the dedicated proxy after ipify confirms the fixed IPv4. Only matching IPinfo results supply location and timezone. Neither the host inventory nor the acceptance report exposes configured addresses.

The host details and VM overview show passive status and surface exceptions first. One explicit online check action runs a fresh local check and then the combined network and browser probe. A dedicated Chrome callback uses a short-lived loopback origin, its own challenge and a socket-to-process check. The console never forwards its control credential to the probe. VM checks reuse the running guest's status, egress and Firefox diagnostics. The UI labels unverified identity, login, Firefox profile and exit comparisons explicitly. It never asks for self-attestation or a login phase. Missing evidence, blocked STUN, failure and inapplicability are separate outcomes. Reports expire within three minutes and require retesting after changes. No probe uses a paid model or guarantees provider acceptance.

The host report separates the proxy and DNS settings, the local IPv6 default route and the dedicated proxy probe. An address proves reachability. An explicit tunnel refusal or a disconnect after CONNECT is a limited observation. Certificate errors, generic TLS failures, DNS errors, timeouts and incomplete evidence pause browser sampling. A completed ICE collection with zero candidates or only mDNS names records an observation without claiming STUN reachability or UDP blocking.

Host details and acceptance share one Web-only comparison after explicit consent. It requires IPv6 disabled in both active settings, an explicitly absent local IPv6 default route, the expected IPv4 exit and a specific TLS interruption before the server certificate (CONNECT 200, ClientHello, curl 35 with SSL_ERROR_SYSCALL, no HTTP response or body). The same dedicated loopback proxy receives up to three CONNECT requests with no TLS payload. Two api6.ipify.org:443 tunnels must each close without data within 1.5 seconds after a complete 200 header. The api.ipify.org:443 control must remain idle for 2.3 seconds. Only this combination records “本次未观察到 IPv6 出口” and permits already authorized Chrome sampling subject to the other checks. The observation applies only to this target. Independent commands and VM policies remain unchanged.

For an identified NY installation, the console uses system tools for a separately confirmed proxy check. It never runs the original launcher or starts Chrome. The operator transfers a short-lived sampling link to an already running, matching NY Chrome. The callback must belong to that process tree. Recognition does not verify the launcher’s variable filtering.

## Release and maintenance

The release includes the prebuilt HTML and requires Apple Command Line Tools Python 3.9+ and system Ruby. Versioned application files and user profiles live separately. Updates are explicit, integrity checked, staged and activated through an atomic launcher switch. Existing instance commands are preserved. Operators can preview and confirm repairs, updates and removal of managed host entry points or stopped VM controls. Disks, account data, browser profiles, settings and backups are retained. Unrecognized installations are never adopted automatically.

## Capabilities and Constraints

- **Single self-contained HTML artifact**. The React app in `dashboard/` builds to `host/status-panel.html`. Both `vmsetup/web.py` and `host/status-panel.py` replace `__PANEL_NONCE__` and `__PANEL_MODE__` before serving it at `/`.
- **Strict Content Security Policy**: `default-src 'none'; script-src 'nonce-<nonce>'; style-src 'nonce-<nonce>'; img-src data:; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'`. No external fonts, stylesheets, scripts, or images; no inline `style="..."` or inline event handlers; system font stacks only; inline SVG allowed only as DOM elements without inline `style` attributes.
- **Test & Security Invariants**: Served HTML must contain `"状态面板"` and `<script nonce="__PANEL_NONCE__">`; all untrusted data rendered as React text or safe DOM elements (never raw HTML interpolation); zero secrets or personal instance details committed to the repository.
- **Four Functional Domains to Preserve Completely**:
  1. **VM Lifecycle Control**: Start VM (with reverse tunnel), Stop VM (with inline secondary confirmation and Escape/Cancel focus return), live elapsed progress tracking (`activeOperation` / `externalLock` polling via `/api/operation`), dismissible operation failure banner with re-verified status summary, and read-only vs missing-credential mode badges.
  2. **Passive diagnostics**:
     - 运行与连接: `vm`, `vm_agent`, `browser` and, on updated controls, `claude_binary` (executable path only, without running the command or checking login)
     - 网络与隔离 (9): `host_proxy`, `tunnel_agent`, `tunnel_listener`, `firewall`, `nftables.service`, `systemd-networkd.service`, `mihomo.service`, `clash_rules`, `clash_connections`
     - 客机环境与边界 (8): `guest_tz`, `guest_locale`, `dns_isolation`, `ipv6_isolation`, `systemd_hardening`, `claude_env_hygiene`, `mount_boundary`, `guest_fonts` (observation-only, excluded from isolation pass/fail gate)
  3. **On-Demand Public Egress Sampling**: Triggered via `/api/egress`; compares actual vs expected IP and timezone, displays region and ASN/Org, computes tri-timezone consistency (expected vs guest vs egress), shows IP purity status, and tracks staleness across route/generation changes.
  4. **On-Demand Guest Firefox Environment Audit (FuckClaude Reference)**: Triggered via `/api/firefox-audit` (local-only) or `/api/firefox-audit-stun` (with Google STUN); displays 0–100 reference score and risk band (or incomplete/local-only state), coverage, WebRTC evidence (current isolation, completed without observed IP, inconclusive, or IP candidate exposed), browser-vs-expected timezone match, 10 weighted signals (marking `timezone` as `Claude 实测`), 4 unweighted automation checks, WebGL/screen/platform device observation, and stale-state warning across VM/browser session changes.

## Brand Commitments

- Primary UI language is Simplified Chinese (`zh-CN`), with technical identifiers (systemd units, IANA timezones, IP/ASN, locale strings, `FuckClaude` reference attribution) kept accurate in English/monospace.
- Honest, calm, technical precision: never conflate heuristic Firefox audit scores with official platform risk decisions or host/guest firewall isolation verdicts.

## Evidence on Hand

- Existing implementation in `host/status-panel.html`, server contract in `host/status-panel.py`, audit scorer in `host/guest-firefox-audit.py`, and test suite in `tests/test_suite.py`.
- The panel bundles its Earth texture, Firefox icon, and Dario illustrations locally, with origin information in `dashboard/assets/NOTICE`. Acceptance captures use synthetic local fixtures (`sandbox-demo`, RFC 5737 TEST-NET IPs `203.0.113.x` / `198.51.100.x`) without exposing personal instances.

## Product Principles

1. **Zero-surprise fail-closed clarity**: Broken, unknown, stale, or stopped states surface immediately above healthy noise; never hide an isolation breach behind a green badge or collapsed scroll depth.
2. **Explicit traffic boundaries**: Passive local inspection is visually and structurally distinct from active on-demand probes (`egress`, `firefox local`, `firefox STUN`) and destructive lifecycle actions (`停止 VM`).
3. **Prioritize the daily checks**: Lead with current local checks and deviations from expected settings. Keep unverified results distinct. The VM overview shows local issues next to the affected group. The standalone panel retains side-by-side egress and Firefox sampling.
4. **Honest provenance**: Every check exposes its measured value, expected invariant, source, and timestamp; heuristic scores clearly state their scope and limitations.

## Accessibility & Inclusion

- Keyboard navigable controls, visible focus rings, proper semantic landmarks and ARIA regions, `Escape` cancellation on destructive confirmation, and `prefers-reduced-motion` support. *(Inferred from existing panel implementation and web accessibility baseline.)*
