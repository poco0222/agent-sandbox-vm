import {useNavigationLock} from "./Care";
import {GlassButton} from "./liquid-glass/glass-button";
import React, {
  useEffect,
  useLayoutEffect,
  useRef,
  useState,
  useSyncExternalStore,
} from "react";
import { GlassTabs } from "./liquid-glass/glass-tabs";
import { GlassAccordion, GlassAccordionItem, GlassAccordionTrigger, GlassAccordionContent } from "./liquid-glass/glass-accordion";
import { GlassButtonGroup, GlassButtonGroupItem, GlassButtonGroupSeparator } from "./liquid-glass/glass-button-group";
import { GlassDialog, GlassDialogContent, GlassDialogTitle, GlassDialogDescription, GlassDialogFooter, GlassDialogClose } from "./liquid-glass/glass-dialog";
import { NavigationGlass } from "./Glass";
import { Clock, Icon, Rows, State } from "./components.jsx";
import VMHome from "./VMHome.jsx";
import {
  ExitArea,
  ExitReport,
  FirefoxArea,
  FirefoxReport,
} from "./Diagnostics.jsx";
import {
  allCheckIds as checkIds, reportedChecks, counts,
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

function checkGroups(checks) {
  return [
    ["运行与连接", "network", reportedChecks(runtimeIds, checks), reportedChecks(gatedRuntimeIds, checks)],
    ["网络与隔离", "shield", networkIds, networkIds],
    ["客机环境与边界", "stack", guestIds, gatedGuestIds],
  ];
}
function Checks({ state, issues, onlyIssues, setOnlyIssues, open, report }) {
  const [expanded, setExpanded] = useState([]);
  const checks = state.local?.checks;
  const groups = checkGroups(checks);
  const required = groups.flatMap((g) => g[3]);
  return (
    <section className="checks" aria-labelledby="checks-heading">
      <header>
        <h2 id="checks-heading" tabIndex={-1}>本机与客机检查</h2>
        <div className="check-tools">
          {(expanded.length > 0 || issues.length > 0 || onlyIssues) && (
            <GlassTabs className="segmented" size="sm" aria-label="检查项筛选"
              options={[{ value: "all", label: "全部" }, { value: "issues", label: "异常 / 未知" }]}
              value={onlyIssues ? "issues" : "all"} onValueChange={next => {
                setOnlyIssues(next === "issues");
                if (next === "issues") setExpanded(groups.filter(([, ,ids]) =>
                  ids.some(id => issues.includes(id))).map(([name]) => name));
              }}/>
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
      <GlassAccordion variant="tiles" multiple value={expanded}
        onValueChange={setExpanded} tint={.88} bounce={false}>
        {groups.map(([name, icon, ids, gated], i) => {
          const displayed = onlyIssues
            ? ids.filter((id) => issues.includes(id))
            : ids;
          if (onlyIssues && !displayed.length) return null;
          const observations = ids.length - gated.length;
          const issue = gated.some((id) => checks?.[id]?.status === "fail");
          return (
            <GlassAccordionItem className="check-group" key={name} value={name}>
              <GlassAccordionTrigger className="check-row">
                <span className="group-name">
                  <span className={"group-icon color-" + i}>
                    <Icon name={icon} />
                  </span>
                  {name}
                </span>
                <span className={"group-state" + (issue ? " problem" : ids.some(id=>issues.includes(id)) ? " attention" : "")}>
                  {checks
                    ? counts(checks, gated) +
                      (observations ? " · " + observations + " 项观察" : "")
                    : "待采集"}
                </span>
              </GlassAccordionTrigger>
              <GlassAccordionContent>
                {displayed.map((id) => {
                  const d = buildCheckDetails(id, state.local);
                  return (
                    <button key={id} className="evidence-row" aria-current={report===id || undefined} onClick={(e) => open(id, e.currentTarget)}>
                      <span>{d.name}</span>
                      <span className="evidence-glance">{d.glance}</span>
                      <span className={d.status === "fail" ? "problem" : issues.includes(id) ? "attention" : ""}>
                        {d.badge}
                        <Icon name="chevron" />
                      </span>
                    </button>
                  );
                })}
              </GlassAccordionContent>
            </GlassAccordionItem>
          );
        })}
      </GlassAccordion>
      {onlyIssues && !issues.length && (
        <p className="empty-list">当前没有异常或未知检查项。</p>
      )}
    </section>
  );
}
function Report({ kind, state, disabled, issues, onlyIssues, setKind, close }) {
  const ref = useRef(null);
  useEffect(() => {
    if (ref.current?.contains(document.activeElement)) return;
    ref.current?.focus({ preventScroll: true });
    ref.current?.scrollIntoView({ block: "start" });
  }, [kind]);
  const allCheckIds = reportedChecks(checkIds, state.local?.checks);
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
          <GlassButton material="tinted"
            id="firefox-audit-local"
            className="secondary"
            disabled={disabled}
            title="查看语言、时区等浏览器配置，跳过公网 STUN 探测"
            onClick={() => state.runFirefoxAudit("local")}
          >
            {state.busy === "firefox-local" ? "正在检查配置…" : "仅检查浏览器配置"}
          </GlassButton>
        )}
        <GlassButton tint={.82} className="quiet" onClick={close}>
          <Icon name="close" />
          收起
        </GlassButton>
      </header>
      {check ? (
        <>
          <p className="report-summary">
            {checkScopeText(kind)} · {check.badge} · 第 {ordered.indexOf(kind)+1} / {ordered.length} 项
          </p>
          <Rows items={check.rows} />
          <GlassButtonGroup className="check-nav" aria-label="浏览检查证据" size="sm">
            <GlassButtonGroupItem disabled={ordered.length===1} onClick={() => move(-1)}>上一项</GlassButtonGroupItem>
            <GlassButtonGroupItem disabled={ordered.length===1} onClick={() => move(1)}>下一项</GlassButtonGroupItem>
            <GlassButtonGroupSeparator/>
            <GlassButtonGroupItem disabled={!issues.some(id=>id!==kind)} onClick={nextIssue}>下一项异常</GlassButtonGroupItem>
          </GlassButtonGroup>
        </>
      ) : kind === "firefox" ? (
        <FirefoxReport state={state} />
      ) : (
        <ExitReport state={state} />
      )}
    </section>
  );
}
function Lifecycle({ state, closeConfirm, blocked }) {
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
  const cleanup = state.powerAction === "cleanup";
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
              {opError.action === "vm_stop" ? "停止 VM" : "启动 VM"} 操作报错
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
      <GlassDialog alert open={confirmingStop} onOpenChange={open => { if (!open) closeConfirm(); }}>
        <GlassDialogContent solid className="panel-dialog" initialFocus="#cancel-stop">
          <GlassDialogTitle>{cleanup ? "确认再次停止" : "确认停止 VM"}</GlassDialogTitle>
          <GlassDialogDescription>
            {cleanup
              ? <>VM 已停止。将先切断 {local?.environment || "当前 VM"} 的反向隧道，再停止本实例的剩余服务，无需启动 VM。</>
              : <>停止 {local?.environment || "当前 VM"} 将先切断反向隧道，并中断 Claude Code 与 Firefox 会话。</>}
          </GlassDialogDescription>
          <GlassDialogFooter>
            <GlassDialogClose id="cancel-stop">取消</GlassDialogClose>
            <GlassButton id="confirm-stop" disabled={blocked} material="tinted" size="lg" className="confirm-stop" pull={false}
              onClick={() => state.startVmOperation("vm_stop")}>确认停止</GlassButton>
          </GlassDialogFooter>
        </GlassDialogContent>
      </GlassDialog>
    </>
  );
}
/** @param {{env?:string, item?:import("./api").Instance, blocked?:boolean, onBusy?:(busy:boolean)=>void, createAction?:import("react").ReactNode, refreshInstances?:()=>void}} props */
export default function Dashboard({env = "", item, blocked, onBusy, refreshInstances, createAction}) {
  const home = Boolean(env);
  const [launching, setLaunching] = useState(false);
  const [panel] = useState(() => createPanel(env, !home));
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
    power = useRef(null);
  function open(kind, trigger) {
    opener.current = trigger;
    setReport(kind);
  }
  function close() {
    setReport(null);
    requestAnimationFrame(() => {
      opener.current?.focus();
      if (document.activeElement===document.body) document.getElementById("checks-heading")?.focus();
    });
  }
  function closeConfirm() {
    cancelStop();
    power.current?.focus();
  }
  useEffect(() => {
    function escape(e) {
      if (e.key === "Escape" && !e.defaultPrevented && !confirmingStop && report &&
          !document.querySelector('[role="dialog"],[role="alertdialog"],[data-glass-popup]')) close();
    }
    document.addEventListener("keydown", escape);
    return () => document.removeEventListener("keydown", escape);
  }, [report, confirmingStop]);
  const c = local?.checks || {};
  const stopped = !localError && c.vm?.status === "stopped";
  const start = state.powerAction === "start";
  const busy = Boolean(
    launching || state.inspection?.running || state.busy || state.opRunning || state.opSubmitting || confirmingStop,
  );
  useNavigationLock(Boolean(launching || state.inspection?.running || state.opRunning || state.opSubmitting ||
    state.busy && state.busy!=="refresh"));
  useLayoutEffect(()=>{
    onBusy?.(busy);
    return ()=>onBusy?.(false);
  }, [busy,onBusy]);
  const disabled = busy || Boolean(localError) || c.vm?.status !== "pass";
  const issues = local
    ? reportedChecks(checkIds, c).filter((id) => isIssueStatus(c[id]?.status || "unknown"))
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
  return (
    <>
      {!env && <header className="appbar">
        <div className="wrap bar-inner" data-glass-host="">
          <NavigationGlass/>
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
      <main className={home ? "wrap vm-home" : "wrap"}>
        <div className="page-head">
          {home ? <div className="vm-title">
            <h1>{env}</h1>
            <State tone={!localError && !state.opRunning && c.vm?.status==="pass" ? "good" : ""}>
              {state.opRunning ? "启停中" : stopped ? "已停止" : localError ? "待确认" :
                c.vm?.status==="pass" ? "运行中" : c.vm?.value==="Broken" ? "异常" : local ? "状态未知" : "读取中…"}
            </State>
          </div> : <div>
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
                Firefox{" "}
                {localError
                  ? "待确认"
                  : c.browser?.status === "not_run"
                    ? "未启动"
                    : label(c.browser?.value)}
              </span>
              <span className={isolation === "隔离检查异常" ? "problem" : isolation === "隔离状态待确认" ? "attention" : ""}>
                {isolation}
              </span>
            </div>
          </div>}
          <div className="page-actions">
            {home && createAction}
            {!home && <span className="update-time">
              {localError ? "上次刷新" : "本地刷新"}{" "}
              <Clock value={local?.checked_at} />
            </span>}
            <GlassButton tint={.82}
              id="refresh"
              aria-busy={state.busy === "refresh"}
              className="quiet"
              disabled={Boolean(
                state.busy || state.opSubmitting || confirmingStop || launching || state.inspection?.running,
              )}
              onClick={() => refresh()}
            >
              <Icon name="refresh" />
              {state.busy === "refresh" ? "正在刷新…" : home ? "刷新本地状态" : "刷新状态"}
            </GlassButton>
            {canControl && !(recordError && start) && (local || localError || state.opRunning) && (
              <GlassButton material="tinted" pull={false}
                ref={power}
                id="vm-action"
                className={start ? "primary" : "power"}
                disabled={blocked || (busy && !confirmingStop)}
                title={start ? "随 VM 一并启动反向隧道" : undefined}
                onClick={() =>
                  start ? state.startVmOperation("vm_start") : askStop()
                }
              >
                <Icon name="power" />
                {state.opSubmitting
                  ? "正在提交…"
                  : start ? "启动 VM" : state.powerAction === "cleanup" ? "再次停止" : "停止 VM"}
              </GlassButton>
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
        <Lifecycle state={state} closeConfirm={closeConfirm} blocked={blocked} />
        {!home && issue && !localError && (!stopped || c[issue]?.status === "fail") && (
          <div className="incident">
            <Icon name="alert" />
            <strong>
              {issues.length} 项异常或待确认
            </strong>
            <span>
              {labels[issue][0]} · {buildCheckDetails(issue, local).glance || "未取得完整证据"}
            </span>
            <button onClick={(e) => open(issue, e.currentTarget)}>
              查看证据
              <Icon name="arrow" />
            </button>
          </div>
        )}
        {!home && !recordError && (
          <div className="workspace">
            <ExitArea state={state} disabled={disabled} open={open} />
            <FirefoxArea state={state} disabled={disabled} open={open} />
          </div>
        )}
        {!home && report && (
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
        {home ? <VMHome env={env} initial={item} state={state} refresh={refresh} busy={busy || blocked}
          setLaunching={setLaunching} refreshInstances={refreshInstances}/> :
        <Checks
          report={report}
          state={state}
          issues={issues}
          onlyIssues={onlyIssues}
          setOnlyIssues={setOnlyIssues}
          open={open}
        />}
      </main>
      {!home && <footer>
        <div className="wrap footer-inner">
          <span>刷新状态仅检查本机与客机</span>
          <span>Firefox 参考分仅用于环境自查</span>
        </div>
      </footer>}
    </>
  );
}
