---
version: 1
slug: "host-status-panel-html"
primary_target: "host/status-panel.html"
related_targets: []
---

# Surface Brief: Sandbox VM Status Panel (`host/status-panel.html`, Revision 3)

- **Scope:** Revision 3 scoped typography (`typeset`) and spatial/whitespace (`layout`) refinement of `host/status-panel.html`, building directly on V2's Hairline-Seamed Graphite Console direction to resolve `2560×1440` bottom dead voids, cramped outer margins, and undersized flat typography while preserving crisp `1920×1080` single-screen equilibrium.
- **Mode:** `operate` (code-led by Operate mode contract)
- **Audience & Job:** Local macOS Apple Silicon developers operating an isolated Lima VZ sandbox VM (`agent-sandbox-vm`) exclusively on `1920×1080` and `2560×1440` desktop displays who verify 23 host/tunnel/firewall/guest isolation checks, inspect per-check evidence, trigger on-demand public egress and guest Firefox FuckClaude fingerprint audits, and safely start/stop the VM.
- **Constraints:** Single self-contained HTML served by `host/status-panel.py` under strict CSP (`default-src 'none'; script-src 'nonce-...'; style-src 'nonce-...'; connect-src 'self'`). Zero external fonts/scripts/images, zero inline `style="..."` or inline event handlers, zero drop-shadow glow, Simplified Chinese UI with technical English/monospace identifiers, `"状态面板"` and `<script nonce="__PANEL_NONCE__">` preserved for `tests/test_suite.py`, all existing APIs and `textContent`-only DOM safety intact.
- **Revision 3 Refinements (on V2's `seed:da2aae41fac3f6b4` direction):**
  - Replaced V2's uniform `0.75rem` soup + timid `17.5px` QHD root bump with an explicit 7-step dual-baseline typography ramp (`12/13/14/15/16/20/24px` at `1920×1080` → `14/15/16/18/20/28/36px` at `2560×1440`).
  - Replaced cramped `18px` bezel padding and compressed `31–34px` rows with dual-baseline spatial rhythm (`22px/20px` outer/pane padding and `39px/32px` rows at 1080p → `32px/28px` padding and `55px/46px` rows at 1440p) and adjusted the main workspace split (`1.24fr : 1fr` @ 1080p, `1.18fr : 1fr` @ 1440p) so both columns fill `1440px` cleanly with zero bottom dead voids and zero WebRTC truncation on `1920×1080`.
  - Upgraded the bottom-left Master-Detail Evidence Inspector to a 2-tier Specification Sheet (`实测状态 | 预期基线` primary plate over a hairline specification grid with `检查归属`, check-specific details, `检查来源`, and `采样时间`) aligned strictly on the 50% vertical centerline extending from the check grids above.
  - Upgraded the bottom-right automation checks and device telemetry lists to hairline-divided rows matching the signal table above, updated SVG score gauge `viewBox="0 0 360 32"` for clean QHD tick spacing, and resolved the `cramped-padding` warning on `.checks-columns`.
- **Memorable Moment:** Full-bleed edge-to-edge hairline-seamed desktop workbench that reads with effortless native desktop authority at both `1920×1080` and `2560×1440` — crisp `28px` verdicts, `36px` score calibration, zero bottom voids, continuous 50% left-pane centerline, and an isolated destructive VM-stop zone.
- **Unresolved Decisions:** Autonomous worker run authorized by user/coordinator brief ("重点看1440p的留白和字号, 还是让他自己来"); no live decision page served.

## Direction contract

- **THESIS:** Refine the Hairline-Seamed Graphite Console with dedicated dual-baseline (`1920×1080` and `2560×1440`) typography and spatial architecture so 1440p gains confident desktop legibility, generous breathing room, and top-to-bottom vertical equilibrium with zero accidental dark voids while preserving V2's zero-AI-slop discipline.
- **OWN-WORLD:** Neutral warm-charcoal graphite continuum (`#111214` / `#15171A` / `#191B1F`), crisp 1px hairline seams (`#262930`, `#1D2026`), high-contrast off-white ink (`#E8EAEE`) and ≥6.3:1 ash metadata (`#929AA8`), syntax-derived semantic state hues only (`#53C685` pass, `#F47670` fail, `#E5B756` warn/hit, `#79B8FF` active/unknown, `#98A0AC` stopped), 0px structural pane radius, 2px hairline emission-line SVG meters, and a physically isolated destructive zone for `停止 VM`.
- **STORY:** On opening at `1920×1080` or `2560×1440`, the operator immediately scans four high-contrast verdicts, 23 passive checks, the 2-tier selected-check evidence sheet, public egress verification, and the full 10-signal Firefox FuckClaude assay without scrolling, squinting, or confronting empty dark slabs.
- **FIRST VIEWPORT:** Full-bleed `100vw × 100vh` tiled layout across both `1920×1080` and `2560×1440`: (1) `50px`/`64px` command bar with far-right isolated `停止 VM` / `启动 VM`; (2) contextual full-bleed alert/stop-confirm strip when active; (3) 4-column seam-divided verdict bar (`20px`/`28px` verdicts); (4) `1.24fr : 1fr` (1080p) / `1.18fr : 1fr` (1440p) seam-tiled workspace with 50%-centerline left passive checks + 2-tier Evidence Specification Sheet and right Public Egress + Firefox FuckClaude assay (`24px`/`36px` score, 0–100 emission-line rail, 10 weighted signals, hairline-divided automation & device specs); (5) `34px`/`44px` zero-egress footer bar.
- **FORM:** Dark-First Developer Console (re-roll round 1 bolder leader `digital-design-canon-dark-first-developer-console`, raised by `operate-c-emission-line-rail`, `vernacular-ephemera-boarding-pass-and-gate-board`, `crouwel-grid-specimen`, `notation-diagram-systems-star-atlas`, and `brand-identity-canon-saville-catalog-sleeve`), `seed:da2aae41fac3f6b4`.
- **FINISH:** unreviewed and undocumented is unfinished; this build ends with the finish review, the verdict, DESIGN.md, and every shipping raster carrying its provenance
