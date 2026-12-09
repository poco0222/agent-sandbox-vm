---
name: Sandbox VM Status Panel
description: Dark-first neutral graphite desktop console separated by 1px hairline seams with dedicated dual-baseline typography and whitespace rhythm for 1920x1080 and 2560x1440 macOS displays.
colors:
  graphite-ground: "#111214"
  graphite-panel: "#15171a"
  graphite-elevated: "#191b1f"
  graphite-hover: "#1e2126"
  graphite-selected: "#21262e"
  graphite-btn-hover: "#23272e"
  graphite-btn-active: "#1c1f25"
  hairline-seam: "#262930"
  hairline-soft: "#1d2026"
  hairline-strong: "#353a44"
  hairline-hover: "#49505e"
  ink-bright: "#ffffff"
  ink-primary: "#e8eaee"
  ink-secondary: "#adb4bf"
  ink-muted: "#929aa8"
  ink-dim: "#7f8896"
  console-cobalt: "#23599c"
  console-cobalt-hover: "#2b68b3"
  console-cobalt-active: "#1c4980"
  console-cobalt-border: "#3672bd"
  console-cobalt-border-hover: "#4c86cf"
  console-cobalt-disabled-bg: "#1a2433"
  console-cobalt-disabled-border: "#243347"
  console-cobalt-disabled-ink: "#7990ad"
  console-cobalt-ink: "#f1f6fc"
  focus-blue: "#6cb6ff"
  selection-blue: "#243b59"
  syntax-pass: "#53c685"
  syntax-pass-bg: "#14221b"
  syntax-pass-sub: "#8ccca8"
  syntax-pass-rail: "#285741"
  syntax-fail: "#f47670"
  syntax-fail-hover-ink: "#ff9c97"
  syntax-fail-solid: "#b93832"
  syntax-fail-solid-hover: "#9e2d28"
  syntax-fail-solid-border: "#d4524c"
  syntax-fail-bg: "#261617"
  syntax-fail-bg-hover: "#311a1c"
  syntax-fail-sub: "#dca19e"
  syntax-fail-line: "#5e2c2c"
  syntax-fail-line-hover: "#9e4340"
  syntax-fail-rail: "#632828"
  syntax-fail-disabled-bg: "#472424"
  syntax-fail-disabled-border: "#5c3030"
  syntax-fail-disabled-ink: "#a68282"
  syntax-fail-iso-disabled-ink: "#8a6464"
  syntax-fail-iso-disabled-border: "#3b2727"
  syntax-warn: "#e5b756"
  syntax-warn-bg: "#231d13"
  syntax-warn-bg-hover: "#2e2517"
  syntax-warn-sub: "#d2b67c"
  syntax-warn-line: "#574521"
  syntax-warn-rail: "#5e4921"
  syntax-unknown: "#79b8ff"
  syntax-unknown-bg: "#151e29"
  syntax-unknown-bg-hover: "#1c2838"
  syntax-unknown-sub: "#9fbce0"
  syntax-unknown-line: "#2d4663"
  syntax-stopped: "#98a0ac"
  syntax-stopped-bg: "#181a1e"
  syntax-info: "#89b4c4"
  meter-bg: "#1f2329"
  meter-cap: "#3a414d"
  meter-muted: "#2b3038"
  meter-tick: "#4e5663"
typography:
  score:
    fontFamily: "ui-monospace, 'SF Mono', SFMono-Regular, Menlo, Monaco, monospace"
    fontSize: "1.5rem"
    fontWeight: 700
    lineHeight: 1.05
    letterSpacing: "-0.03em"
  score-qhd:
    fontFamily: "ui-monospace, 'SF Mono', SFMono-Regular, Menlo, Monaco, monospace"
    fontSize: "2.25rem"
    fontWeight: 700
    lineHeight: 1.05
    letterSpacing: "-0.03em"
  verdict:
    fontFamily: "-apple-system, BlinkMacSystemFont, 'PingFang SC', 'Hiragino Sans GB', 'Segoe UI', sans-serif"
    fontSize: "1.25rem"
    fontWeight: 650
    lineHeight: 1.2
    letterSpacing: "-0.025em"
  verdict-qhd:
    fontFamily: "-apple-system, BlinkMacSystemFont, 'PingFang SC', 'Hiragino Sans GB', 'Segoe UI', sans-serif"
    fontSize: "1.75rem"
    fontWeight: 650
    lineHeight: 1.2
    letterSpacing: "-0.025em"
  title:
    fontFamily: "-apple-system, BlinkMacSystemFont, 'PingFang SC', 'Hiragino Sans GB', 'Segoe UI', sans-serif"
    fontSize: "1rem"
    fontWeight: 600
    lineHeight: 1.25
    letterSpacing: "-0.015em"
  heading:
    fontFamily: "-apple-system, BlinkMacSystemFont, 'PingFang SC', 'Hiragino Sans GB', 'Segoe UI', sans-serif"
    fontSize: "0.9375rem"
    fontWeight: 600
    lineHeight: 1.3
    letterSpacing: "0em"
  heading-qhd:
    fontFamily: "-apple-system, BlinkMacSystemFont, 'PingFang SC', 'Hiragino Sans GB', 'Segoe UI', sans-serif"
    fontSize: "1.125rem"
    fontWeight: 600
    lineHeight: 1.3
    letterSpacing: "0em"
  body:
    fontFamily: "-apple-system, BlinkMacSystemFont, 'PingFang SC', 'Hiragino Sans GB', 'Segoe UI', sans-serif"
    fontSize: "0.875rem"
    fontWeight: 500
    lineHeight: 1.45
    letterSpacing: "0em"
  data:
    fontFamily: "-apple-system, BlinkMacSystemFont, 'PingFang SC', 'Hiragino Sans GB', 'Segoe UI', sans-serif"
    fontSize: "0.8125rem"
    fontWeight: 500
    lineHeight: 1.4
    letterSpacing: "0em"
  meta:
    fontFamily: "ui-monospace, 'SF Mono', SFMono-Regular, Menlo, Monaco, monospace"
    fontSize: "0.75rem"
    fontWeight: 500
    lineHeight: 1.4
    letterSpacing: "0em"
rounded:
  none: "0px"
  sm: "3px"
spacing:
  xs: "6px"
  sm: "10px"
  md: "16px"
  lg: "20px"
  edge-fhd: "22px"
  xl: "28px"
  edge-qhd: "32px"
components:
  button-primary:
    backgroundColor: "{colors.console-cobalt}"
    textColor: "{colors.console-cobalt-ink}"
    rounded: "{rounded.sm}"
    padding: "0 12px"
    height: "30px"
  button-primary-hover:
    backgroundColor: "{colors.console-cobalt-hover}"
    textColor: "{colors.console-cobalt-ink}"
  button-secondary:
    backgroundColor: "{colors.graphite-elevated}"
    textColor: "{colors.ink-primary}"
    rounded: "{rounded.sm}"
    padding: "0 12px"
    height: "30px"
  button-danger-isolated:
    backgroundColor: "{colors.graphite-ground}"
    textColor: "{colors.syntax-fail}"
    rounded: "{rounded.sm}"
    padding: "0 12px"
    height: "30px"
  button-danger:
    backgroundColor: "{colors.syntax-fail-solid}"
    textColor: "{colors.ink-bright}"
    rounded: "{rounded.sm}"
    padding: "0 12px"
    height: "30px"
  pane-surface:
    backgroundColor: "{colors.graphite-panel}"
    textColor: "{colors.ink-primary}"
    rounded: "{rounded.none}"
    padding: "13px 22px"
---

# Design System: Sandbox VM Status Panel

## Overview

**Creative North Star: "The Hairline-Seamed Graphite Console"**

This visual system defines the local macOS desktop diagnostics and lifecycle control console (`host/status-panel.html`) for `agent-sandbox-vm`, engineered exclusively for `1920×1080` and `2560×1440` displays. It rejects floating SaaS cards, pastel pill badges, and decorative sidebars in favor of a full-bleed matte graphite surface partitioned strictly by 1px hairline seams so every operational layer fits cleanly inside a single desktop viewport with zero accidental bottom voids.

Revision 3 replaces uniform root scaling with an explicit dual-baseline typography and spatial rhythm system (`1920×1080` base stepping up purposefully at `≥ 2240px` for `2560×1440`), pairs a 50%-centerline-aligned 2-tier Evidence Specification Inspector on the left with hairline-divided automation and device telemetry rows on the right, and balances pane proportions (`1.24fr : 1fr` at 1080p, `1.18fr : 1fr` at 1440p) so both resolutions achieve edge-to-edge architectural equilibrium.

**Key Characteristics:**
- Neutral warm-charcoal graphite continuum (`#111214` / `#15171A` / `#191B1F`) with zero blue-slate cast and zero ambient glow.
- Full-bleed edge-to-edge tiled panes (`0px` structural radius) separated strictly by `1px` seams (`#262930`, `#1D2026`).
- Dedicated 7-step dual-baseline typography scale (`12px–24px` at `1920×1080`, `14px–36px` at `2560×1440`) compensating for light-on-dark readability.
- 50% continuous architectural centerline down the left workbench (2-up runtime checks → 2-column network/guest checks → 2-column actual/expected evidence plate → 2×2 specification grid).
- Plain typographic state readouts, 2px hairline emission-line SVG meters, and a physically isolated destructive VM-stop zone behind a dashed hairline border.

## Colors

Color does functional work only: charcoal steps establish pane structure, ash-graphite tones organize passive metadata at ≥5.2:1 contrast, and syntax-derived hues mark real operational status and primary controls.

### Primary
- **Console Cobalt** (`console-cobalt`, `console-cobalt-hover`, `console-cobalt-active`, `console-cobalt-border`): Used exclusively for primary active triggers (`检测公网出口`, `仅本地检测`, `启动 VM`).
- **Focus Blue** (`focus-blue`): Keyboard `:focus-visible` outlines and active filter-tab underlines.

### Neutral
- **Graphite Ground & Panels** (`graphite-ground`, `graphite-panel`, `graphite-elevated`, `graphite-hover`, `graphite-selected`): Tonal continuum separating the base canvas, section headers, hover rows, and the currently selected check in the master-detail inspector.
- **Hairline Seams** (`hairline-seam`, `hairline-soft`, `hairline-strong`, `hairline-hover`): `1px` architectural gridlines partitioning every pane, table row, and inspector cell.
- **Ink Ramp** (`ink-bright`, `ink-primary`, `ink-secondary`, `ink-muted`, `ink-dim`): Cool-neutral off-white and ash scale maintaining ≥5.2:1 WCAG AA contrast across all dark graphite grounds (`#929aa8` muted text sits above 6.3:1 on `#15171a`).

### Semantic Syntax States
- **Pass** (`syntax-pass`, `syntax-pass-bg`, `syntax-pass-sub`, `syntax-pass-rail`): Verified pass states and healthy isolation checks.
- **Fail / Breach** (`syntax-fail`, `syntax-fail-solid`, `syntax-fail-bg`, `syntax-fail-sub`, `syntax-fail-line`, `syntax-fail-rail`): Failed isolation invariants, egress mismatches, operation errors, and destructive stop confirmation.
- **Warn / Stale / Hit** (`syntax-warn`, `syntax-warn-bg`, `syntax-warn-sub`, `syntax-warn-line`, `syntax-warn-rail`): Stale samples (`待重测`), medium-risk Firefox scores, and triggered fingerprint signals.
- **Unknown / Active** (`syntax-unknown`, `syntax-unknown-bg`, `syntax-unknown-sub`, `syntax-unknown-line`): Unresolved telemetry, in-flight VM start/stop timers, and `Claude 实测` tags.
- **Stopped / Info** (`syntax-stopped`, `syntax-stopped-bg`, `syntax-info`): Stopped VM state and observation-only telemetry (`Firefox 会话`, `客机字体观察`).

### Named Rules
**The Zero-Pill-Soup Rule.** Status in tables, verdicts, and headers is communicated via colored typography and a single crisp geometric indicator (`6–10px`)—never by wrapping every word in bordered pastel pill boxes.

**The Hue-Tinted Subtext Rule.** Secondary values inside tinted semantic rows (`fail`, `warn`, `unknown`) are always tinted from that surface's hue (`#dca19e`, `#d2b67c`, `#9fbce0`) rather than flat gray.

## Typography

**Display & Body Font:** macOS system sans (`-apple-system, BlinkMacSystemFont, "PingFang SC", "Hiragino Sans GB", "Segoe UI", sans-serif`) — zero external font requests under `default-src 'none'` CSP.
**Label/Mono Font:** `ui-monospace, "SF Mono", SFMono-Regular, Menlo, Monaco, monospace`

**Character:** Explicit 7-level desktop console ramp tuned independently for `1920×1080` and `2560×1440` (`@media (min-width: 2240px)`) rather than a flat wall of `12px` text. On `2560×1440`, every readable label sits at `14px–16px`, section headings and key readouts at `18px`, topbar title at `20px`, verdicts at `28px`, and the Firefox risk score at `36px`.

### Dual-Baseline Hierarchy
- **Score** (`--fs-score`, 700, mono, lh `1.05`, tracking `-0.03em`): `1.5rem` (`24px`) at 1080p → `2.25rem` (`36px`) at 1440p (`0 / 100` FuckClaude reference score).
- **Verdict** (`--fs-verdict`, 650, lh `1.2`, tracking `-0.025em`): `1.25rem` (`20px`) at 1080p → `1.75rem` (`28px`) at 1440p (top 4-column operational verdicts).
- **Title** (`--fs-title`, 600, lh `1.25`, tracking `-0.015em`): `1rem` (`16px`) at 1080p → `1.25rem` (`20px`) at 1440p (top bar `状态面板`).
- **Heading / Primary Readout** (`--fs-heading`, 600, lh `1.3`): `0.9375rem` (`15px`) at 1080p → `1.125rem` (`18px`) at 1440p (pane headings, egress IP/timezone actuals, inspector actual/expected readouts).
- **Body / Primary Row** (`--fs-body`, 500, lh `1.45`): `0.875rem` (`14px`) at 1080p → `1rem` (`16px`) at 1440p (check names, signal names, inspector specification values, alert banners).
- **Data / Control** (`--fs-data`, 400–500, lh `1.4`): `0.8125rem` (`13px`) at 1080p → `0.9375rem` (`15px`) at 1440p (check summaries, status text, mono telemetry, buttons, filter tabs, group subbars, automation & device rows).
- **Meta / Footnote** (`--fs-meta`, 400–500, lh `1.4`): `0.75rem` (`12px`) at 1080p → `0.875rem` (`14px`) at 1440p (timestamps, expected hints, table column headers, inspector labels, footer, SVG gauge ticks).

### Named Rules
**The Tabular Figures Rule.** Every count, score, IP, timezone offset, weight, PID, and timestamp uses `font-variant-numeric: tabular-nums` so columns stay rock-steady across refreshes.

## Layout

Full-bleed `100vw` edge-to-edge desktop workbench (`min-height: 100vh`) engineered for exact first-screen balance at both `1920×1080` and `2560×1440` with zero bottom dead voids and zero horizontal overflow:

1. **Top Command Bar (`50px` @ 1080p / `64px` @ 1440p)**: Generous outer horizontal inset (`22px` @ 1080p / `32px` @ 1440p), left identity (`状态面板 | sandbox-demo | 本地刷新 · Firefox`), right passive `刷新状态`, and far-right physically separated destructive zone (`24px`–`32px` margin + padding + `1px` seam) housing `停止 VM` / `启动 VM`.
2. **Contextual Alert Strip**: Full-bleed seam-bounded rows for `#notice`, `#op-notice`, and inline `#stop-confirm` (`0px` when idle).
3. **4-Column Verdict Strip**: Edge-to-edge equal columns (`padding: 13px 22px` @ 1080p → `20px 32px` @ 1440p) for `VM / Orca`, `隔离与首跳`, `公网出口`, and `客机 Firefox 指纹`.
4. **2-Column Tiled Main Workspace (`1.24fr : 1fr` @ 1080p → `1.18fr : 1fr` @ 1440p)**:
   - **Left (`~55%` @ 1080p / `~54%` @ 1440p)**: Continuous 50% vertical centerline unifying 2-up `运行与连接` (6 checks in 3 rows), side-by-side `网络与隔离` (9 rows) and `客机环境与边界` (8 rows) (`39px` row height @ 1080p → `55px` @ 1440p), and the anchored 2-tier `检查证据详情` Evidence Specification Sheet (Tier 1 actual-vs-expected comparison plate + Tier 2 hairline-divided specification cells with `检查归属`, check-specific fields, `检查来源`, and `采样时间`).
   - **Right (`~45%` @ 1080p / `~46%` @ 1440p)**: `公网出口采样` comparison plate (actual vs expected IP, timezone, tri-timezone + region/ASN/purity) stacked above `客机 Firefox 环境（FuckClaude 参考）` (controls, 0–100 emission-line spectrum, all 10 weighted signals at `32px` @ 1080p → `46px` @ 1440p with untruncated WebRTC telemetry, and hairline-divided 4 automation checks | 3 device telemetry rows).
5. **Bottom Footer Bar (`34px` @ 1080p / `44px` @ 1440p)**: Zero-egress traffic boundary notice and FuckClaude MIT attribution.
6. **Narrower Desktop Fallback (`≤ 1440px`)**: Collapses cleanly to a single main column and 2×2 verdict grid.

## Elevation & Depth

**Zero drop shadows and zero glow effects.** Containment and spatial separation are established strictly through `1px` hairline seams (`#262930`, `#1D2026`) and subtle single-step charcoal luminance shifts (`#111214` → `#15171A` → `#191B1F` → `#21262E`).

### Named Rules
**The Seam-Only Architecture Rule.** Structural panels never float on margins, never cast shadows, and never carry rounded corners (`border-radius: 0`); they meet flush along shared 1px seams.

## Shapes

- **Structural Panes**: `0px` corner radius (`rounded.none`), flush edge-to-edge seams.
- **Interactive Buttons & Tags**: Crisp `3px` corner radius (`rounded.sm`) — utilitarian, never pillowy.
- **Geometric Status Marks**: Solid circle (`pass` / `fail` / `warn` / `info`), hollow ring (`unknown` / `not_run`), sharp `0px`-radius square (`stopped`), and 2px–4px razor-sharp SVG hairlines for meters.

## Components

### Buttons
Crisp `30px` (@ 1080p) / `36px` (@ 1440p) controls (`3px` radius, `0 12px` → `0 16px` padding, `140ms cubic-bezier(0.16, 1, 0.3, 1)` transitions, inset `2px` `:focus-visible` ring).
- **Primary**: `console-cobalt` fill with `console-cobalt-border` hairline border (`检测公网出口`, `仅本地检测`, `启动 VM`).
- **Secondary**: `graphite-elevated` fill with `hairline-strong` border (`刷新状态`, `含公网 STUN 采样`, `取消`, `下一条异常`).
- **Isolated Destructive**: Transparent background with `1px dashed syntax-fail-line` border and `syntax-fail` ink (`停止 VM`), solidifying on hover/focus and separated by 48–64px total horizontal spacing + seam from safe controls.
- **Confirmed Destructive**: Solid `syntax-fail-solid` crimson (`确认停止`) inside the inline confirmation bar.

### Filter Tabs
Flush hairline-underlined buttons (`全部 23` / `异常 N`) with a `2px` bottom `focus-blue` indicator when active—no enclosing rounded container.

### Master-Detail Check Rows & 2-Tier Evidence Specification Sheet
Clickable full-width seam-divided rows (`min-height: 39px` @ 1080p / `55px` @ 1440p) highlight on selection (`graphite-selected` `#21262E`) and drive the anchored 2-tier Evidence Specification Sheet: Tier 1 pairs `实测状态` and `预期基线` side-by-side at heading scale (`15px` / `18px`), while Tier 2 renders all check-specific evidence, `检查归属`, `检查来源`, and `采样时间` in a hairline grid aligned with the 50% centerline above.

### Signature Components
- **2px Emission-Line Calibration Spectrum (`0–100`)**: Strict-CSP inline SVG (`viewBox="0 0 360 32"`) 3px charcoal-banded risk rail (`0–30` / `31–60` / `61–100`) with calibrated tick lines and a crisp 4×13px vertical emission marker at the measured score.
- **Hairline Weighted Signal Meters**: Inline SVG 2px weight-capacity track scaled against max weight (`24`) overlaid with a 4px amber/vermilion emission bar when a FuckClaude signal hits (`64×6px` @ 1080p → `88×8px` @ 1440p).

## Do's and Don'ts

### Do:
- **Do** keep structural panes flush edge-to-edge along `1px` seams with dedicated 1080p and 1440p type/spacing tokens so both monitors achieve natural top-to-bottom density without bottom voids.
- **Do** maintain the continuous 50% centerline down the left workbench (runtime checks, network/guest columns, and the 2-tier evidence inspector).
- **Do** isolate destructive lifecycle controls (`停止 VM`) with deliberate empty space and dashed-outline restraint before confirmation.
- **Do** keep all CSS/JS inside nonce-bound tags with zero inline `style="..."` attributes, zero external requests, and ≥5.2:1 WCAG AA contrast on all dark graphite surfaces.

### Don't:
- **Don't** flatten typography into uniform `12px` text across a `2560×1440` monitor or rely on a tiny root font bump that leaves bottom dead voids.
- **Don't** reintroduce floating rounded cards on a light-gray backdrop, dark SaaS sidebars, or bordered rounded pill badges around every table value.
- **Don't** add neon glows, diffuse drop shadows, gradient text, fake rounded-square checkbox logos, or kickers above headings.
