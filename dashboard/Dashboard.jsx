import React, {
  useEffect,
  useRef,
  useState,
  useSyncExternalStore,
} from "react";
import { Clock, Icon, Rows, State } from "./components.jsx";
import {
  ExitArea,
  ExitReport,
  FirefoxArea,
  FirefoxReport,
} from "./Diagnostics.jsx";
import {
  allCheckIds,
  createPanel,
  buildCheckDetails,
  checkScopeText,
  gatedGuestIds,
  gatedRuntimeIds,
  guestIds,
  isolationIds,
  isIssueStatus,
  label,
  labels,
  networkIds,
  runtimeIds,
} from "./panel.js";
import "./panel.css";

const groups = [
  ["运行与连接", "network", runtimeIds, gatedRuntimeIds],
  ["网络与隔离", "shield", networkIds, networkIds],
  ["客机环境与边界", "stack", guestIds, gatedGuestIds],
];
const required = groups.flatMap((g) => g[3]);
function counts(checks, ids, overall = false) {
  const tally = { pass: 0, fail: 0, unknown: 0, not_run: 0 };
  for (const id of ids) {
    const s = checks[id]?.status;
    if (s === "warn" || s === "fail") tally.fail++;
    else if (s === "stopped" || s === "not_run") tally.not_run++;
    else if (s === "pass") tally.pass++;
    else tally.unknown++;
  }
  const all = tally.pass === ids.length;
  return [
    all
      ? tally.pass + " 项" + (overall ? "必检" : "") + "通过"
      : tally.pass +
        " / " +
        ids.length +
        " 项" +
        (overall ? "必检" : "") +
        "通过",
    tally.fail && tally.fail + " 项异常",
    tally.unknown && tally.unknown + " 项未知",
    tally.not_run && tally.not_run + " 项未检测",
  ]
    .filter(Boolean)
    .join(" · ");
}
function Checks({ state, issues, onlyIssues, setOnlyIssues, open }) {
  const [expanded, setExpanded] = useState(null);
  const checks = state.local?.checks;
  return (
    <section className="checks" aria-labelledby="checks-heading">
      <header>
        <h2 id="checks-heading">本机与客机检查</h2>
        <div className="check-tools">
          {(expanded !== null || issues.length > 0 || onlyIssues) && (
            <div className="check-filter segmented" role="group" aria-label="检查项筛选">
              {[
                [false, "全部"],
                [true, "异常 / 未知"],
              ].map(([filter, text]) => (
                <button
                  key={text}
                  aria-pressed={onlyIssues === filter}
                  onClick={() => setOnlyIssues(filter)}
                >
                  {text}
                </button>
              ))}
            </div>
          )}
          <p>
            {checks
              ? (state.localError ? "上次状态 · " : "") +
                counts(checks, required, true) +
                " · 2 项观察"
              : state.localError
                ? "本地状态未取得"
                : "正在读取本地状态…"}
          </p>
        </div>
      </header>
      <div className="settings-list">
        {groups.map(([name, icon, ids, gated], i) => {
          const displayed = onlyIssues
            ? ids.filter((id) => issues.includes(id))
            : ids;
          if (onlyIssues && !displayed.length) return null;
          const observations = ids.length - gated.length;
          const issue = gated.some((id) => checks?.[id]?.status === "fail");
          return (
            <div className="check-group" key={name}>
              <button
                className="check-row"
                aria-expanded={expanded === i}
                aria-controls={"group-" + i}
                onClick={() => setExpanded(expanded === i ? null : i)}
              >
                <span className="group-name">
                  <span className={"group-icon color-" + i}>
                    <Icon name={icon} />
                  </span>
                  {name}
                </span>
                <span className={"group-state" + (issue ? " problem" : "")}>
                  {checks
                    ? counts(checks, gated) +
                      (observations ? " · " + observations + " 项观察" : "")
                    : "待采集"}
                  <Icon name="chevron" />
                </span>
              </button>
              <div id={"group-" + i} hidden={expanded !== i}>
                {expanded === i &&
                  displayed.map((id) => {
                    const d = buildCheckDetails(id, state.local);
                    return (
                      <button
                        key={id}
                        className="evidence-row"
                        onClick={(e) => open(id, e.currentTarget)}
                      >
                        <span>{d.name}</span>
                        <span className="evidence-glance">{d.glance}</span>
                        <span className={d.status === "fail" ? "problem" : ""}>
                          {d.badge}
                          <Icon name="chevron" />
                        </span>
                      </button>
                    );
                  })}
              </div>
            </div>
          );
        })}
        {onlyIssues && !issues.length && (
          <p className="empty-list">当前没有异常或未知检查项。</p>
        )}
      </div>
    </section>
  );
}
function Report({ kind, state, disabled, issues, onlyIssues, setKind, close }) {
  const ref = useRef(null);
  useEffect(() => {
    ref.current?.focus({ preventScroll: true });
    ref.current?.scrollIntoView({ block: "start" });
  }, [kind]);
  const check = allCheckIds.includes(kind) ? buildCheckDetails(kind, state.local) : null;
  const title = check
    ? check.name
    : kind === "firefox"
      ? "Firefox 检测明细"
      : "公网出口明细";
  const ordered = onlyIssues && issues.includes(kind) ? issues : allCheckIds;
  function move(dir) {
    setKind(
      ordered[(ordered.indexOf(kind) + dir + ordered.length) % ordered.length],
    );
  }
  function nextIssue() {
    const following = allCheckIds.slice(allCheckIds.indexOf(kind) + 1);
    setKind(following.find((id) => issues.includes(id)) || issues[0]);
  }
  return (
    <section
      className="report-sheet"
      ref={ref}
      tabIndex={-1}
      aria-label={title}
      id="report"
    >
      <header>
        <h2>{title}</h2>
        {kind === "firefox" && (
          <button
            id="firefox-audit-local"
            className="secondary"
            disabled={disabled}
            title="查看语言、时区等浏览器配置，跳过公网 STUN 探测"
            onClick={() => state.runFirefoxAudit("local")}
          >
            {state.busy === "firefox-local" ? "正在检查配置…" : "仅检查浏览器配置"}
          </button>
        )}
        <button className="quiet" onClick={close}>
          <Icon name="close" />
          收起
        </button>
      </header>
      {check ? (
        <>
          <p className="report-summary">
            {checkScopeText(kind)} · {check.badge}
          </p>
          <Rows items={check.rows} />
          <nav className="check-nav" aria-label="浏览检查证据">
            <button onClick={() => move(-1)}>上一项</button>
            <button onClick={() => move(1)}>下一项</button>
            <button disabled={!issues.length} onClick={nextIssue}>
              下一项异常
            </button>
          </nav>
        </>
      ) : kind === "firefox" ? (
        <FirefoxReport state={state} />
      ) : (
        <ExitReport state={state} />
      )}
    </section>
  );
}
function Lifecycle({ state, cancel, closeConfirm }) {
  const {
    activeOperation,
    opRunning,
    opError,
    localError,
    local,
    confirmingStop,
    elapsed,
  } = state;
  const checks = local?.checks || {};
  const action = activeOperation?.action;
  const prolonged =
    (action === "vm_start" && elapsed > 95) ||
    (action === "vm_stop" && elapsed > 40);
  return (
    <>
      {opRunning && (
        <div className="notice">
          <Icon name="power" />
          <span>
            {action === "vm_start"
              ? "正在启动 VM 与反向隧道"
              : action === "vm_stop"
                ? "正在切断隧道并停止 VM"
                : "外部进程正在启停 VM"}{" "}
            · 已用 {elapsed} 秒{prolonged ? "，仍在等待完成" : ""}
          </span>
        </div>
      )}
      {opError && (
        <div className="incident" role="alert">
          <Icon name="alert" />
          <div>
            <strong>
              {opError.action === "vm_stop" ? "停止 VM" : "启动 VM"}操作报错
            </strong>
            <p>{label(opError.code)}</p>
            {localError ? (
              <p>复查失败，下方可能保留操作前的状态。</p>
            ) : (
              local && (
                <p>
                  复查结果 ·{" "}
                  {["vm", "vm_agent", "tunnel_agent", "tunnel_listener"]
                    .map((id) => labels[id][0] + " " + label(checks[id]?.value))
                    .join(" · ")}
                </p>
              )
            )}
          </div>
          <button onClick={state.dismissOperationError}>关闭</button>
        </div>
      )}
      {confirmingStop && (
        <div className="incident" role="group" aria-label="确认停止 VM">
          <Icon name="power" />
          <span>
            停止 {local?.environment || "当前 VM"} 将先切断反向隧道，并中断 Orca
            与 Firefox 会话。
          </span>
          <div className="confirm-actions">
            <button ref={cancel} id="cancel-stop" onClick={closeConfirm}>
              取消
            </button>
            <button
              id="confirm-stop"
              className="confirm-stop"
              onClick={() => state.startVmOperation("vm_stop")}
            >
              确认停止
            </button>
          </div>
        </div>
      )}
    </>
  );
}
/** @param {{env?: string, Pairing?: React.ComponentType<{env: string, state: import("./api").PairingState}>}} props */
export default function Dashboard({ env = "", Pairing }) {
  const [panel] = useState(() => createPanel(env));
  const { subscribe, getSnapshot, refresh, askStop, cancelStop } = panel;
  useEffect(() => {
    refresh();
    return panel.dispose;
  }, [panel]);
  const state = useSyncExternalStore(subscribe, getSnapshot),
    { local, localError, recordError, canControl, confirmingStop } = state;
  const [report, setReport] = useState(null),
    [onlyIssues, setOnlyIssues] = useState(false);
  const opener = useRef(null),
    power = useRef(null),
    cancel = useRef(null);
  function open(kind, trigger) {
    opener.current = trigger;
    setReport(kind);
  }
  function close() {
    setReport(null);
    requestAnimationFrame(() => opener.current?.focus());
  }
  function closeConfirm() {
    cancelStop();
    power.current?.focus();
  }
  useEffect(() => {
    if (confirmingStop) cancel.current?.focus();
  }, [confirmingStop]);
  useEffect(() => {
    function escape(e) {
      if (e.key === "Escape") {
        if (confirmingStop) closeConfirm();
        else if (report) close();
      }
    }
    document.addEventListener("keydown", escape);
    return () => document.removeEventListener("keydown", escape);
  }, [report, confirmingStop]);
  const c = local?.checks || {};
  const stopped = !localError && c.vm?.status === "stopped";
  const busy = Boolean(
    state.busy || state.opRunning || state.opSubmitting || confirmingStop,
  );
  const disabled = busy || Boolean(localError) || c.vm?.status !== "pass";
  const issues = local
    ? allCheckIds.filter((id) => isIssueStatus(c[id]?.status || "unknown"))
    : [];
  const issue = issues.find((id) => c[id]?.status === "fail") || issues[0];
  const iso = isolationIds.map((id) => c[id]?.status);
  let isolation = "隔离状态待确认";
  if (local && !localError) {
    if (iso.includes("fail")) isolation = "隔离检查异常";
    else if (stopped) isolation = "客机隔离未检测";
    else if (iso.every((s) => s === "pass")) isolation = "隔离规则符合";
    else if (
      isolationIds.every(
        (id) =>
          c[id]?.status === "pass" ||
          (id === "clash_connections" && c[id]?.status === "not_run"),
      )
    )
      isolation = "隔离规则符合 · 待观测连接";
  }
  const paired = ["ready", "connected", "ready / connected"].includes(
    c.orca?.value,
  );
  return (
    <>
      {!env && <header className="appbar">
        <div className="wrap bar-inner">
          <div className="brand">
            <Icon name="stack" />
            <b>状态面板</b>
            <span className="environment">
              {local?.environment || (localError ? "环境未读取" : "读取环境中")}
            </span>
          </div>
          <span className="mode">
            {state.writable
              ? canControl
                ? "本机控制"
                : "只读视图 · 缺少控制凭证"
              : "源码预览 · 只读"}
          </span>
        </div>
      </header>}
      <main className="wrap">
        <div className="page-head">
          <div>
            <h1>检测概览</h1>
            <div className="health">
              <State
                tone={
                  !localError && !state.opRunning && c.vm?.status === "pass"
                    ? "good"
                    : ""
                }
              >
                VM{" "}
                {state.opRunning
                  ? "启停中"
                  : localError
                    ? "待确认"
                    : label(c.vm?.value)}
              </State>
              <span>
                Orca{" "}
                {localError
                  ? "待确认"
                  : paired
                    ? "已连接"
                    : label(c.orca?.value)}
              </span>
              <span>
                Firefox{" "}
                {localError
                  ? "待确认"
                  : c.browser?.status === "not_run"
                    ? "未启动"
                    : label(c.browser?.value)}
              </span>
              <span className={isolation === "隔离检查异常" ? "problem" : ""}>
                {isolation}
              </span>
            </div>
          </div>
          <div className="page-actions">
            <span className="update-time">
              {localError ? "上次刷新" : "本地刷新"}{" "}
              <Clock value={local?.checked_at} />
            </span>
            <button
              id="refresh"
              aria-busy={state.busy === "refresh"}
              className="quiet"
              disabled={Boolean(
                state.busy || state.opSubmitting || confirmingStop,
              )}
              onClick={() => refresh()}
            >
              <Icon name="refresh" />
              {state.busy === "refresh" ? "正在刷新…" : "刷新状态"}
            </button>
            {canControl && !(recordError && stopped) && (local || localError || state.opRunning) && (
              <button
                ref={power}
                id="vm-action"
                className={stopped ? "quiet" : "power"}
                disabled={busy && !confirmingStop}
                title={stopped ? "随 VM 一并启动反向隧道" : undefined}
                onClick={() =>
                  stopped ? state.startVmOperation("vm_start") : askStop()
                }
              >
                <Icon name="power" />
                {state.opSubmitting
                  ? "正在提交…"
                  : stopped
                    ? "启动 VM"
                    : "停止 VM"}
              </button>
            )}
          </div>
        </div>
        {recordError && (
          <div className="incident" role="alert">
            <Icon name="alert" />
            <strong>部署记录无法读取</strong>
            <span>仅可查看状态和停机。请从可信备份恢复本实例的 status.json 并核对权限后刷新。</span>
          </div>
        )}
        {(localError || state.probeError) && (
          <div className="incident" role="alert">
            <Icon name="alert" />
            <span>
              {label(localError || state.probeError)}
              {localError && local ? "。下面保留上次读取的数据。" : ""}
            </span>
          </div>
        )}
        <Lifecycle state={state} cancel={cancel} closeConfirm={closeConfirm} />
        {issue && !localError && (
          <div className="incident">
            <Icon name="alert" />
            <strong>
              {c[issue]?.status === "fail" ? "检查未通过" : "检查待确认"}
            </strong>
            <span>
              {labels[issue][0]} ·{" "}
              {buildCheckDetails(issue, local).glance || "未取得完整证据"}
            </span>
            <button onClick={(e) => open(issue, e.currentTarget)}>
              查看证据
              <Icon name="arrow" />
            </button>
          </div>
        )}
        {!recordError && (!env || local) && <>
          {Pairing && <Pairing env={env} state={state.pairing} />}
          <div className="workspace">
            <ExitArea state={state} disabled={disabled} open={open} />
            <FirefoxArea state={state} disabled={disabled} open={open} />
          </div>
        </>}
        {report && (
          <Report
            kind={report}
            state={state}
            disabled={disabled}
            issues={issues}
            onlyIssues={onlyIssues}
            setKind={setReport}
            close={close}
          />
        )}
        <Checks
          state={state}
          issues={issues}
          onlyIssues={onlyIssues}
          setOnlyIssues={setOnlyIssues}
          open={open}
        />
      </main>
      <footer>
        <div className="wrap footer-inner">
          <span>刷新状态仅检查本机与客机</span>
          <span>Firefox 参考分仅用于环境自查</span>
        </div>
      </footer>
    </>
  );
}
