import React from "react";
import { time, exitRegion } from "./panel.js";

const paths = {
  terminal: (
    <>
      <rect x="2.5" y="3.5" width="19" height="17" rx="3" />
      <path d="m6.5 8 4 4-4 4M13.5 16h4" />
    </>
  ),
  globe: (
    <>
      <circle cx="12" cy="12" r="9" />
      <ellipse cx="12" cy="12" rx="4" ry="9" />
      <path d="M3 12h18" />
    </>
  ),
  browser: (
    <>
      <rect x="2" y="4" width="20" height="16" rx="2.5" />
      <path d="M2 9h20M6 6.5h.1m3 0h.1" />
    </>
  ),
  refresh: (
    <>
      <path d="M20 10a8 8 0 0 0-14-4L3.5 8.5M4 14a8 8 0 0 0 14 4l2.5-2.5" />
      <path d="M3.5 4v4.5H8M20.5 20v-4.5H16" />
    </>
  ),
  arrow: <path d="M4 12h15m-6-6 6 6-6 6" />,
  chevron: <path d="m9 5 7 7-7 7" />,
  power: (
    <>
      <path d="M12 2v10M7 4.5a8.5 8.5 0 1 0 10 0" />
    </>
  ),
  check: <path d="m4 12 5 5L20 6" />,
  stack: (
    <>
      <path d="m3 7 9-4 9 4-9 4-9-4Zm0 5 9 4 9-4M3 17l9 4 9-4" />
    </>
  ),
  shield: (
    <>
      <path d="m12 2 8 3v6c0 5-3 8-8 11-5-3-8-6-8-11V5l8-3Z" />
      <path d="m8.5 11 2.5 2.5 4.5-5" />
    </>
  ),
  sliders: (
    <>
      <path d="M3 7h7m4 0h7M3 17h11m4 0h3" />
      <circle cx="12" cy="7" r="2" />
      <circle cx="16" cy="17" r="2" />
    </>
  ),
  close: <path d="m6 6 12 12M18 6 6 18" />,
  alert: (
    <>
      <path d="m12 3 10 17H2L12 3Z" />
      <path d="M12 8v5m0 3v.1" />
    </>
  ),
  network: (
    <>
      <rect x="9" y="2.5" width="6" height="5" />
      <path d="M12 8v5M5 16v-3h14v3" />
      <rect x="2" y="16" width="6" height="5" />
      <rect x="16" y="16" width="6" height="5" />
    </>
  ),
};
export function Icon({ name, size = 20 }) {
  return (
    <svg
      aria-hidden="true"
      width={size}
      height={size}
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth="1.65"
      strokeLinecap="round"
      strokeLinejoin="round"
    >
      {paths[name]}
    </svg>
  );
}

export function State({ children, tone = "" }) {
  return (
    <span className={"state " + tone}>
      <i aria-hidden="true" />
      {children}
    </span>
  );
}
export function Clock({ value }) {
  if (!value) return <>—</>;
  const date = new Date(value);
  return (
    <time dateTime={value} title={time(value)}>
      {Number.isNaN(date.getTime())
        ? value
        : date.toLocaleTimeString("zh-CN", { hour12: false })}
    </time>
  );
}
export function Rows({ items }) {
  return (
    <dl className="data-rows">
      {items
        .filter(([, v]) => v !== "" && v != null)
        .map(([k, v]) => (
          <div key={k}>
            <dt>{k}</dt>
            <dd>{v}</dd>
          </div>
        ))}
    </dl>
  );
}
export function ExitSummary({sample, status, busy, disabled, onCheck, children}) {
  return <section className="exit-summary" aria-label="公网出口">
    <div>
      <dl>
        <div><dt>公网 IP</dt><dd>{sample?.egress_ip || "未检测"}</dd></div>
        <div><dt>出口地区</dt><dd>{exitRegion(sample?.meta) || "—"}</dd></div>
        <div><dt>出口时区</dt><dd>{sample?.timezone || "—"}</dd></div>
      </dl>
      <div className="exit-note" role="status">
        {status}
        {sample?.checked_at && <span>{time(sample.checked_at)}</span>}
      </div>
    </div>
    <div className="exit-control">
      <button type="button" className="quiet" disabled={disabled || busy} aria-busy={busy} onClick={onCheck}>
        <Icon name="refresh"/>{busy ? "正在检测…" : "联网检测出口"}
      </button>
      {children}
    </div>
  </section>;
}

export function Facts({ items }) {
  return (
    <div className="facts">
      {items.map(([k, v]) => (
        <div key={k}>
          <span>{k}</span>
          <strong>{v || "—"}</strong>
        </div>
      ))}
    </div>
  );
}
export function DetailsButton({ children, kind, open, disabled }) {
  return (
    <button
      className="text-link"
      disabled={disabled}
      onClick={(e) => open(kind, e.currentTarget)}
    >
      {children}
      <Icon name="chevron" />
    </button>
  );
}
