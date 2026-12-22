import {GlassButton} from "./liquid-glass/glass-button";
import React from "react";
import { Switch } from "./liquid-glass/controls/Switch";
import Globe from "./Globe.jsx";
import Dario from "./Dario.jsx";
import {
  Clock,
  DetailsButton,
  Facts,
  Icon,
  Rows,
  State,
} from "./components.jsx";
import {
  bandLabel,
  computeTriTimezoneStatus,
  timezoneState,
  egressTitle,
  envBadgeInfo,
  envCheckMeta,
  extractAuditSignals,
  extractEnvChecksMap,
  formatEgressRegion,
  formatRawSignalValue,
  incompleteReasonText,
  label,
  normalizeEnvStatus,
  normalizeSignalStatus,
  signalBadgeInfo,
  signalLabels,
  time,
} from "./panel.js";

function CompareAddress({ actual, expected, historical }) {
  const addresses = [actual, expected];
  const ipv4 = addresses.every((v) => !v || /^\d{1,3}(\.\d{1,3}){3}$/.test(v));
  return (
    <div className="address-pair">
      <div className={"ip-compare" + (ipv4 ? "" : " long-ip")}>
        {addresses.map((value, i) => (
          <div key={i} className={"address-row " + (i ? "expected" : "actual")}>
            <span className="addr-label">
              {i ? "预期出口 IP" : historical ? "上次实测 IP" : "实测公网 IP"}
            </span>
            <div className="address" aria-label={value || "暂无读数"}>
              {value && ipv4 ? (
                value.split(".").map((part, j) => (
                  <React.Fragment key={j}>
                    {j > 0 && <span className="period">.</span>}
                    <span
                      className={
                        addresses.every(Boolean) &&
                        actual.split(".")[j] !== expected.split(".")[j]
                          ? "different"
                          : ""
                      }
                    >
                      {part}
                    </span>
                  </React.Fragment>
                ))
              ) : (
                <span
                  className={
                    "blank" +
                    (actual && expected && actual !== expected
                      ? " different"
                      : "")
                  }
                >
                  {value || "—"}
                </span>
              )}
            </div>
          </div>
        ))}
      </div>
    </div>
  );
}
function egressReason(s) {
  if (s.fallback_reason)
    return (
      "ipinfo.io " + label(s.reason) + " · 1.1.1.1 " + label(s.fallback_reason)
    );
  return s.reason && !["matched", "mismatch"].includes(s.reason)
    ? label(s.reason)
    : egressTitle(s);
}
function purityText(purity) {
  if (purity?.status === "scored") {
    const band = { high: "高", medium: "中", low: "低" }[purity.band];
    return `${purity.score} / 100 · ${band}纯净度${purity.partial ? "（部分来源）" : ""}`;
  }
  if (purity?.reason === "http_error" && purity.http_status)
    return `原站返回 HTTP ${purity.http_status}`;
  return purity?.reason ? label(purity.reason) : "本次无读数";
}
function sourceStatus(status) {
  const labels = {
    ok: "已返回数据",
    unconfigured: "原站未配置",
    unavailable: "暂不可用",
    error: "查询失败",
  };
  return Object.hasOwn(labels, status) ? labels[status] : "状态未知";
}
export function expired(s) {
  return Boolean(
    s && (s.stale || Date.now() - Date.parse(s.checked_at) >= 300000),
  );
}
function reachabilityText(s) {
  if (!s) return "待检测";
  if (s.reachability === "reachable") return "公网可达";
  if (s.reachability === "unreachable") return "公网不可达";
  return s.status === "not_run" ? "未检测" : "待确认";
}
export function ExitArea({ state, disabled, open }) {
  const s = state.lastSample,
    pending = state.busy === "probe",
    stopped = state.local?.checks?.vm?.status === "stopped";
  const historical = Boolean(
    s &&
    (expired(s) || pending || stopped || state.localError || state.opRunning),
  );
  let status = s
    ? egressTitle(s)
        .replace(/^VPS /, "")
        .replace(/^公网可达，/, "")
    : "未检测";
  let summary = s ? egressReason(s) : "从客机检测公网 HTTPS 和出口 IP";
  const zone = s?.status === "pass" && timezoneState(s, state.local);
  if (zone) {
    if (zone !== "matched") status = zone==="mismatch" ? "时区有偏差" : "时区待确认";
    summary = "出口 IP 匹配，" + ({
      matched:"三方时区一致", mismatch:"时区信息不一致",
      attention:"客机时区检查需复核", unknown:"三方时区待确认",
    })[zone];
  }
  if (expired(s)) {
    status = "待复测";
    summary = "上次样本已过期，请重新检测";
  }
  if (stopped) {
    status = "VM 已停止";
    summary = s ? "显示停止前的样本" : "启动 VM 后可检测";
  }
  if (state.localError) {
    status = "当前状态未知";
    summary = s ? "保留上次出口样本" : "等待本地状态恢复";
  }
  if (state.opRunning) {
    status = "VM 启停中";
    summary = s ? "显示启停前的样本" : "等待 VM 启停完成";
  }
  if (pending) {
    status = "检测中";
    summary = s ? "正在检测，显示上次样本" : "正在检测公网 HTTPS";
  }
  const tone =
    !s || stopped
      ? ""
      : historical
        ? "wait"
        : s.status === "pass"
          ? zone==="matched" ? "good" : "wait"
          : s.status === "fail" || s.reachability === "unreachable"
            ? "fail"
            : "wait";
  const region = formatEgressRegion(s?.meta);
  return (
    <article
      className={"module exit-area" + (pending ? " loading" : "")}
      aria-label="VPS 公网出口"
    >
      <div className="exit-top">
        <Globe meta={s?.meta} historical={historical || !s} />
        <header className="module-head">
          <h2>
            <span className="network-icon">
              <Icon name="globe" />
            </span>
            VPS 公网出口
          </h2>
          <State tone={tone}>{status}</State>
        </header>
        <CompareAddress
          actual={s?.actual?.ip}
          expected={s?.expected?.ip}
          historical={historical}
        />
        {region && (
          <span className={s.meta.loc ? "sr-only" : "map-region"}>
            {region}
          </span>
        )}
      </div>
      <div className="plate">
        <Facts
          items={[
            ["HTTPS 连通性", reachabilityText(s)],
            ["出口时区", s?.actual?.timezone],
          ]}
        />
        <div className="sample-meta">
          <span role="status">{summary}</span>
          {s && (
            <span>
              采样 <Clock value={s.checked_at} />
            </span>
          )}
        </div>
      </div>
      {state.isolationWarning && <p role="alert">网络隔离未确认，已暂停自动检测。手动检测会访问公网，可能暴露当前出口，结果仅供诊断。</p>}
      <div className="actions">
        <GlassButton material="tinted"
          id="probe"
          className="primary"
          onClick={() => state.probe()}
          disabled={disabled}
        >
          <Icon name="refresh" />
          {pending ? "正在检测…" : s ? "重新检测出口" : "检测出口"}
        </GlassButton>
        {state.canControl && (
          <div className="auto" id="auto-egress" aria-busy={state.busy === "preference"}>
            <Switch label="打开时自动检测" size="sm" theme="dark" color="#34865c"
              key={state.preferenceReset}
              checked={state.local?.panel?.auto_egress === true}
              disabled={!state.local || Boolean(state.busy || state.opRunning || state.opSubmitting || state.confirmingStop)}
              onChange={state.setAutoEgress}/>
          </div>
        )}
        <DetailsButton open={open} kind="exit" disabled={!s}>
          出口明细
        </DetailsButton>
      </div>
    </article>
  );
}
export function ExitReport({ state }) {
  const s = state.lastSample;
  if (!s) return null;
  const sources = s.purity?.sources;
  let reputationSources;
  if (s.purity?.source === "fuckclaude") {
    reputationSources = sources ? (
      <>
        proxycheck.io · {sourceStatus(sources.proxycheck)}<br />
        AbuseIPDB · {sourceStatus(sources.abuseipdb)}
      </>
    ) : s.purity.status === "scored" ? "此记录未保存来源，可重新检测" : "未取得来源明细";
  }
  const history = expired(s) || state.localError || state.local?.checks?.vm?.status === "stopped" || state.opRunning || state.busy === "probe";
  const source =
    s.status === "not_run"
      ? "Lima"
      : s.fallback_reason
        ? "reviewer · ipinfo.io / 1.1.1.1"
        : "reviewer · ipinfo.io";
  return (
    <>
      <p className="report-summary">
        {history ? "上次样本 · " : ""}
        {egressTitle(s)} · {time(s.checked_at)}
      </p>
      <div className="report-columns">
        <Rows
          items={[
            ["HTTPS 连通性", reachabilityText(s)],
            ["实测公网 IP", s.actual?.ip || "—"],
            ["预期出口 IP", s.expected?.ip || "—"],
            ["地区", formatEgressRegion(s.meta)],
            ["归属（ASN / Org）", s.meta?.org],
            ["IP 纯净度", purityText(s.purity)],
            ["本次信誉源", reputationSources],
          ]}
        />
        <Rows
          items={[
            ["实测出口时区", s.actual?.timezone || "—"],
            ["预期时区", s.expected?.timezone || "—"],
            ["当前客机时区", state.local?.checks?.guest_tz?.system_tz || "—"],
            ["三方时区校验", computeTriTimezoneStatus(s, state.local)],
            ["检测结果", egressReason(s)],
            ["检查来源", source],
            ["原站地理与归属数据", sources && `ipwho.is · ${sourceStatus(sources.ipwho)}`],
          ]}
        />
      </div>
      <p className="credit">
        {s.purity?.source === "fuckclaude" && "评分由 FuckClaude 根据可用的第三方信誉数据计算。"}
        地球底图来自 Solar System Scope（CC BY 4.0），按出口采样返回的坐标投影。
      </p>
    </>
  );
}

const tzIds = ["timezone", "tz", "system-timezone", "system_timezone"];
function signalName(s) {
  return (
    s.label_zh || s.label || signalLabels[s.id] || s.name || s.id || "环境信号"
  );
}
function measuredSignal(s) {
  return ["hit", "clear"].includes(normalizeSignalStatus(s));
}
function auditView(a, local) {
  const signals = extractAuditSignals(a);
  const error =
    a &&
    (a.status === "not_run" ||
      a.status === "error" ||
      (a.status === "unknown" && !signals.length));
  const rtc = a?.webrtc;
  const webrtc = !a ? "待采样" : rtc?.title || (a.mode === "local" ? "未测公网 STUN" : "无法确认");
  const detail = rtc?.detail || "旧版或无效样本，请重新检测。";
  for (const sig of signals.filter(s => /^webrtc/i.test(s.id))) {
    sig.raw = webrtc;
    if (!rtc || rtc.state === "unknown" || rtc.state === "pass") sig.status = "unknown";
  }
  const count = signals.filter(measuredSignal).length;
  const total = a?.coverage?.total ?? (signals.length || 10);
  const complete =
    a?.mode === "stun" &&
    ["observed", "fail"].includes(rtc?.state) &&
    a.coverage?.complete === true &&
    count === total && total === 10 &&
    Number.isFinite(a.score);
  const reason = error
    ? label(a.reason || a.error || "audit_failed")
    : incompleteReasonText(a);
  const zone =
    a?.browser_tz ||
    a?.detected_tz ||
    signals.find((s) => tzIds.includes(s.id))?.raw;
  const target = a?.expected_tz || local?.checks?.guest_tz?.expected_tz;
  const tzMatch =
    a?.tz_matches_expected ?? (zone && target ? zone === target : null);
  return {
    signals,
    error,
    count,
    total,
    complete,
    reason,
    zone,
    target,
    tzMatch,
    webrtc,
    detail,
  };
}
export function FirefoxArea({ state, disabled, open }) {
  const a = state.firefoxAudit,
    v = auditView(a, state.local),
    pending = state.busy.startsWith("firefox-");
  const stopped = state.local?.checks?.vm?.status === "stopped",
    old = Boolean(
      a && (a.stale || pending || stopped || state.opRunning || state.localError),
    );
  const mode = a?.mode === "stun" ? "含公网 STUN" : "仅本地采样";
  const hits = v.signals.filter(
    (s) => normalizeSignalStatus(s) === "hit",
  ).length;
  let mood = "idle";
  let title = "等待采样",
    summary = "联网检测将使用 Google 的两台 STUN 主机。";
  if (a) {
    if (v.error) {
      mood = "unavailable";
      title = a.status === "not_run" ? "未检测" : "检测未完成";
      summary = v.reason;
    } else if (a.webrtc?.state === "fail") {
      title = v.webrtc;
      mood = v.complete ? bandLabel(a.score, a.band)[1] : "partial";
      summary = v.detail;
    } else if (v.complete) {
      const [risk, tone] = bandLabel(a.score, a.band);
      title = risk.split(" ")[0];
      mood = tone;
      summary = hits
        ? "本次采集中有 " + hits + " 项信号命中。"
        : "本次采集的信号均未命中。";
    } else {
      mood = "partial";
      title =
        a.mode === "local" && v.count === v.total - 1
          ? "本地采样完成"
          : "部分采样完成";
      summary = a.webrtc?.state === "pass"
        ? "ICE 超时，未见 IP，客机 UDP 丢弃计数符合重传节奏。"
        : a.webrtc?.state === "unknown" ? v.detail : v.reason;
    }
  }
  if (a?.stale) {
    mood = "stale";
    title = "样本待重测";
    summary = "运行状态、隔离检查或会话已变化，以下为上次结果。";
  }
  if (stopped) {
    mood = "unavailable";
    title = "VM 已停止";
    summary = a ? "显示停止前的样本。" : "启动 VM 后可采样。";
  }
  if (state.localError || state.opRunning) {
    mood = "unavailable";
    title = state.opRunning ? "VM 启停中" : "当前状态未知";
    summary = a ? "以下为上次结果。" : "等待本地状态就绪。";
  }
  if (pending) {
    mood = "scanning";
    title = "正在采样";
    summary = a
      ? "保留上次结果，等待本次检测完成。"
      : "正在读取客机 Firefox 环境。";
  }
  const sessionHint =
    state.local?.checks?.browser?.value === "active"
      ? "在当前 Firefox 会话内打开一次性诊断页"
      : state.canControl
        ? "先校验公网出口，临时 Firefox 会话将在检测完成后关闭"
        : "只读模式需要已打开的客机 Firefox 会话";
  const foot = a
    ? old
      ? "上次采样"
      : v.error
        ? "本次检测未取得有效报告"
        : v.complete
          ? "已包含公网 STUN"
          : mode + "，未计算完整参考分"
    : sessionHint;
  return (
    <article
      className={"module firefox" + (pending ? " loading" : "")}
      aria-label="Firefox 环境检测"
    >
      <header className="module-head">
        <h2>
          <span className="firefox-icon" aria-hidden="true" />
          Firefox 环境检测
        </h2>
        <span className="report-mode">
          {old ? "上次样本" : !a ? "尚无样本" : v.complete ? "完整采样" : mode}
        </span>
      </header>
      <div className="assay">
        <div className="assay-heading">
          <div role="status">
            <h3 className={!old && !stopped && (a?.webrtc?.state==="fail" || mood==="fail") ? "problem" : mood==="warn" ? "attention" : ""}>{title}</h3>
            <p>{summary}</p>
          </div>
          {a && !v.error && (
            <div className="result-number">
              <strong>{v.complete ? a.score : v.count}</strong>
              <span>/ {v.complete ? 100 : v.total}</span>
              <small>
                {old ? "上次" : ""}
                {v.complete ? "第三方参考分" : "已采信号"}
              </small>
            </div>
          )}
        </div>
        <Dario mood={mood} />
        <div className="coverage">
          <div className="coverage-label">
            <span>采样覆盖</span>
            <span>{a ? v.count + " / " + v.total + " 项" : "尚未开始"}</span>
          </div>
          <div
            className={"coverage-track" + (old ? " historical" : "")}
            aria-hidden="true"
          >
            {Array.from({ length: v.total }, (_, i) => {
              const sig = v.signals[i];
              return (
                <i
                  key={i}
                  className={sig && measuredSignal(sig) ? "measured" : ""}
                  title={
                    sig
                      ? signalName(sig) +
                        " · " +
                        (/^webrtc/i.test(sig.id) ? v.webrtc : signalBadgeInfo(normalizeSignalStatus(sig))[0])
                      : undefined
                  }
                />
              );
            })}
          </div>
        </div>
      </div>
      <div className="plate">
        <Facts
          items={[
            ["浏览器时区", v.zone],
            ["WebRTC", !old ? v.webrtc : a.webrtc?.state === "fail" ? "上次 · " + v.webrtc : "待重测"],
          ]}
        />
        <div className="sample-meta">
          <span>{foot}</span>
          {a && (
            <span>
              采样 <Clock value={a.checked_at} />
            </span>
          )}
        </div>
      </div>
      {state.isolationWarning && <p role="alert" className="problem">
        {state.isolationReason}未通过或无法确认，已暂停公网探测。可在「检测明细」中仅检查已打开的 Firefox 会话。
      </p>}
      <div className="actions">
        <GlassButton material="tinted"
          id="firefox-audit-stun"
          className="primary"
          title={"向 stun.l.google.com 和备用主机 stun1.l.google.com 发送探测，服务方可看到来源。计数受干扰时可能在原页面补测一次。" + sessionHint}
          disabled={disabled || state.isolationWarning}
          onClick={() => state.runFirefoxAudit("stun")}
        >
          {state.busy === "firefox-stun" ? "正在完整检测…" : "运行 Firefox 检测"}
        </GlassButton>
        <DetailsButton open={open} kind="firefox">
          检测明细
        </DetailsButton>
      </div>
    </article>
  );
}
export function FirefoxReport({ state }) {
  const a = state.firefoxAudit;
  if (!a) return (
    <p className="report-summary" role="status">
      {state.busy.startsWith("firefox-") ? "正在读取客机 Firefox 环境…" : "尚无检测结果。"}
    </p>
  );
  const v = auditView(a, state.local),
    dev = a.device || {},
    env = extractEnvChecksMap(a);
  const historical =
    a.stale || state.local?.checks?.vm?.status === "stopped" || state.busy.startsWith("firefox-") || state.opRunning || state.localError;
  const mode = a.mode === "stun" ? "含公网 STUN" : "仅本地";
  const summary = v.error
    ? v.reason
    : v.complete
      ? "参考分 " + a.score + " / 100 · " + bandLabel(a.score, a.band)[0]
      : "未计算完整总分 · " + v.reason;
  return (
    <>
      <p className="report-summary">
        {historical ? "上次样本 · " : ""}
        {a.webrtc?.state==="fail" && <><strong className="problem">WebRTC 发现 IP 候选，隔离检查未通过。</strong><br/></>}
        {mode} · {summary} · {time(a.checked_at)}
      </p>
      {!v.error && (
        <>
          <div className="report-columns">
            <div>
              <h3>加权环境信号 <small className="signal-hint">左右滑动查看全部列</small></h3>
              <div className="signal-scroll" role="region" aria-label="加权环境信号" tabIndex={0}>
              <table className="signals">
                <thead>
                  <tr>
                    {["信号", "权重", "观测值", "分值", "状态"].map((k) => (
                      <th key={k}>{k}</th>
                    ))}
                  </tr>
                </thead>
                <tbody>
                  {v.signals.map((sig, i) => {
                    const contribution = sig.contribution ?? sig.points,
                      st = normalizeSignalStatus(sig);
                    return (
                      <tr key={i}>
                        <th scope="row">
                          {signalName(sig)}
                          {tzIds.includes(sig.id) && <small>Claude 实测</small>}
                        </th>
                        <td>{sig.weight ?? "—"}</td>
                        <td>{formatRawSignalValue(sig)}</td>
                        <td>
                          {measuredSignal(sig) && Number.isFinite(contribution)
                            ? (contribution > 0 ? "+" : "") + contribution
                            : "—"}
                        </td>
                        <td className={st === "hit" ? "problem" : ""}>
                          {st === "unknown" && /^webrtc/i.test(sig.id) ? (a.webrtc?.state === "pass" ? "不计分" : "无法确认") : signalBadgeInfo(st)[0]}
                        </td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
              </div>
            </div>
            <div>
              <h3>自动化特征 · 不计分</h3>
              <Rows
                items={envCheckMeta.map(([id, title]) => {
                  const item = env.get(id),
                    detail =
                      item && typeof item === "object"
                        ? (item.raw ?? item.detail ?? item.value)
                        : null;
                  return [
                    title,
                    [
                      envBadgeInfo(normalizeEnvStatus(item))[0],
                      detail != null ? String(detail) : "",
                    ]
                      .filter(Boolean)
                      .join(" · "),
                  ];
                })}
              />
              <h3>设备与会话观察</h3>
              <Rows
                items={[
                  ["平台", dev.platform || "—"],
                  [
                    "屏幕",
                    [dev.screen, dev.dpr != null ? "DPR " + dev.dpr : ""]
                      .filter(Boolean)
                      .join(" · ") || "—",
                  ],
                  [
                    "渲染器",
                    [
                      dev.renderer_class ? label(dev.renderer_class) : "",
                      dev.webgl_renderer,
                    ]
                      .filter(Boolean)
                      .join(" · ") || "—",
                  ],
                  [
                    "浏览器 / 预期时区",
                    (v.zone || "—") + " / " + (v.target || "—"),
                  ],
                  [
                    "时区比对",
                    v.tzMatch == null
                      ? "待确认"
                      : v.tzMatch
                        ? "一致"
                        : "不匹配",
                  ],
                  ["WebRTC", v.webrtc + "。" + v.detail],
                  ["采样覆盖", v.count + " / " + v.total],
                ]}
              />
            </div>
          </div>
          <p className="credit">
            Firefox 信号权重参考
            LinXiaoTao/FuckClaude（MIT），仅供本地环境一致性自查。
          </p>
        </>
      )}
    </>
  );
}
