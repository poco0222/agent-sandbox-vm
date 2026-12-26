import React, {useState} from "react";
import {Link} from "react-router";
import {canRebind} from "./request";
import {simulation} from "./api";
import {Activity, ArrowRight, ChevronRight, CircleAlert, CircleCheck, CircleHelp, Globe2, LoaderCircle,
  MapPin, RefreshCw, Route, Server, ShieldCheck, Terminal, X} from "lucide-react";
import {GlassButton} from "./liquid-glass/glass-button";
import {GlassDialog, GlassDialogContent, GlassDialogTitle, GlassDialogDescription, GlassDialogFooter,
  GlassDialogTrigger, GlassDialogClose} from "./liquid-glass/glass-dialog";
import {Clock, Rows} from "./components.jsx";
import {Command, StartClaude} from "./Care";
import {expired, ExitReport, FirefoxReport} from "./Diagnostics.jsx";
import Globe from "./Globe.jsx";
import Maintenance from "./Maintenance";
import {label, buildCheckDetails, egressTitle, timezoneState, exitMatches, exitRegion, showVMCommand, time} from "./panel.js";
import css from "./Console.module.css";

const groups = [
  [Route, "网络连接", "宿主代理、隧道与首跳", ["host_proxy","tunnel_agent","tunnel_listener","clash_rules","clash_connections"]],
  [ShieldCheck, "网络隔离", "防火墙、DNS 与挂载边界", ["firewall","nftables.service","dns_isolation","ipv6_isolation","mount_boundary","systemd_hardening"]],
  [Server, "系统环境", "系统服务、语言与时区", ["vm","vm_agent","systemd-networkd.service","mihomo.service","guest_locale","guest_tz","browser","guest_fonts"]],
  [Terminal, "Claude Code", "客机命令与环境变量", ["claude_binary","claude_env_hygiene"]],
];
function issues(ids, checks) {
  return ids.filter(id => {
    const item = checks[id];
    if (id === "browser" || id === "guest_fonts") return item?.status === "fail";
    if (id === "clash_connections" && item?.status === "not_run" && item.value === 0) return false;
    return item?.status !== "pass";
  });
}

function Confirm({title, trigger, action, disabled, children, onConfirm}) {
  const [open, setOpen] = useState(false);
  return <GlassDialog open={open} onOpenChange={setOpen}>
    <GlassDialogTrigger asChild><button type="button" className="quiet" disabled={disabled}>{trigger}</button></GlassDialogTrigger>
    <GlassDialogContent solid className="panel-dialog" initialFocus=".vm-cancel">
      <GlassDialogTitle>{title}</GlassDialogTitle>
      <GlassDialogDescription>{children}</GlassDialogDescription>
      <GlassDialogFooter className="vm-confirm-actions">
        <GlassDialogClose className="vm-cancel">取消</GlassDialogClose>
        <GlassButton material="tinted" className={css.primary} disabled={disabled}
          onClick={()=>{setOpen(false); onConfirm();}}>{action}</GlassButton>
      </GlassDialogFooter>
    </GlassDialogContent>
  </GlassDialog>;
}

function Exit({state, disabled, verified, stopped}) {
  const sample = state.lastSample;
  const testing = state.busy === "probe";
  const history = expired(sample) || state.opRunning || state.opSubmitting || state.localError ||
    state.local?.checks?.vm?.status !== "pass";
  const matched = sample && exitMatches(sample, state.local);
  const tone = testing || !sample ? undefined : history ? "history" : matched ? "pass" : sample.status==="fail" ? "fail" : "warn";
  const status = testing ? "检测中" : !sample ? "尚未检测" : history ? "历史样本 · 待复测" :
    matched ? "与预期一致" : sample.status !== "pass" ? egressTitle(sample) :
    timezoneState(sample,state.local)==="mismatch" ? "时区有偏差" : "时区待确认";
  const ip = typeof sample?.actual?.ip === "string" && sample.actual.ip;
  return <section className="vm-card vm-exit" aria-label="公网出口">
    <Globe meta={sample?.meta} historical={history}/>
    <header><h2><Globe2/>公网出口</h2><span role="status" data-tone={tone}>{status}</span></header>
    <div className="vm-address">
      <strong data-long={!ip || ip.includes(":")}>{ip || (sample ? "未取得地址" : "等待检测")}</strong>
      {sample ? <>
        {exitRegion(sample.meta) && <span><MapPin/>{exitRegion(sample.meta)}</span>}
        {sample.actual?.timezone && <small>{sample.actual.timezone}</small>}
      </> : <small>{stopped ? "VM 已停止，启动后可检测出口" : verified ? "部署验收时出口匹配，尚无独立采样" : "联网检测后显示地址、地区和时区"}</small>}
    </div>
    {!history && !testing && sample?.status==="unknown" && sample.reason && sample.reason!=="matched" &&
      <small role="status">{label(sample.reason)}</small>}
    {state.isolationWarning && <small>请先核对{state.isolationReason}，再检测出口。</small>}
    <div className="vm-exit-actions">
      <GlassButton tint={.85} className="quiet" disabled={disabled} aria-busy={testing}
        onClick={()=>state.probe()} title={simulation ? "生成一次虚构出口样本" : "客机将访问公网获取出口样本，实例会保留最近一次结果"}>
        <RefreshCw/>{testing ? "检测中…" : "检测出口"}
      </GlassButton>
      {sample?.checked_at && <small><Clock value={sample.checked_at}/> 采样 · </small>}<small>{simulation ? "模拟检测" : "联网检测"}</small>
      {sample && <DetailDialog title="公网出口明细" trigger={<button className="vm-view">查看明细<ChevronRight/></button>}>
        <ExitReport state={state}/>
      </DetailDialog>}
    </div>
  </section>;
}

export function DetailDialog({title, trigger, children}) {
  return <GlassDialog>
    <GlassDialogTrigger asChild>{trigger}</GlassDialogTrigger>
    <GlassDialogContent solid className="panel-dialog vm-dialog" initialFocus=".vm-close">
      <div className="vm-dialog-head">
        <GlassDialogTitle>{title}</GlassDialogTitle>
        <GlassDialogClose className="vm-close" aria-label="关闭"><X aria-hidden="true"/></GlassDialogClose>
      </div>
      <div className={css.dialogBody+" vm-dialog-body"} tabIndex={0} role="region" aria-label={title+"内容"}>{children}</div>
    </GlassDialogContent>
  </GlassDialog>;
}

function LocalGroup({group:[Icon, name, description, ids], state, busy, refresh, canRepair, managed}) {
  const checks = state.local.checks;
  const problems = issues(ids, checks);
  const failed = problems.find(id => checks[id]?.status === "fail");
  const id = failed || problems[0];
  const binary = ids.includes("claude_binary");
  const idle = ids.includes("clash_connections") && checks.clash_connections?.status === "not_run";
  const tunnel = problems.some(key => key.startsWith("tunnel_") && checks[key]?.status === "fail");
  const reason = id && buildCheckDetails(id, state.local);
  const unavailable = id==="claude_binary" && !checks[id];
  const tone = failed ? "fail" : id ? "unknown" : "pass";
  const Status = failed ? CircleAlert : id ? CircleHelp : CircleCheck;
  return <div className="vm-local">
    <DetailDialog title={name} trigger={
      <button className="vm-group">
        <i><Icon/></i><strong>{name}</strong>
        <span>{reason ? reason.name + " · " + (reason.glance || reason.badge) : idle ? "首跳空闲 · 隧道已连接" : description}</span>
        <b data-tone={tone}><Status/>{failed ? "异常" : id ? "待确认" : binary ? "2.1.332 已核验" : "正常"}</b>
        <ChevronRight aria-hidden="true"/>
      </button>}>
      <p className="report-summary">{description} · 本地采集于 {time(state.local.checked_at)}</p>
      {Array.from(new Set([...problems,...ids])).map(key=>{
        const detail = buildCheckDetails(key, state.local);
        const problem = problems.includes(key);
        return <section key={key} className="vm-evidence" data-problem={problem}>
          <div>
            <h3>{detail.name}</h3>
            <span data-tone={problem && detail.status!=="fail" ? "unknown" : detail.status}>
              {detail.status==="info" ? "观察项" : detail.badge}
            </span>
          </div>
          <Rows items={detail.rows.filter(([label])=>label!=="采样时间")}/>
        </section>;
      })}
    </DetailDialog>
    {id && <div className="vm-advice">
      <p>{unavailable && !managed ? "原控制脚本未提供命令状态，请从原控制目录核对版本。" : unavailable ? "旧版未提供命令状态，请停止 VM 并在「维护」中更新控制脚本。" :
        tunnel ? "反向隧道断开，无法使用预期出口。请确认宿主代理运行，再恢复连接。" :
        id==="host_proxy" ? "客机无法连接宿主代理。请启动部署时选择的代理并核对端口。" :
        id.startsWith("clash_") ? "首跳路由未确认。请检查代理授权和规则模式。客户端重载后请重新选择节点并部署。" :
        id==="claude_binary" && checks.claude_binary?.outdated ? "请停止 VM 并在「维护」中更新控制脚本，再启动 VM 核验版本。" :
        id==="claude_binary" ? "需要官方 Claude Code 2.1.332。可通过「重新选择首跳」沿用原节点，重新填写落地并确认网络维护后部署。" :
        binary ? "启动条件未满足。请检查客机命令环境。" :
        "启动条件未确认。请查看这项状态的明细，对照预期修复后重新检查。"}</p>
      {tunnel && canRepair && <Confirm title="恢复反向隧道" trigger="恢复连接" action="确认恢复"
        disabled={busy} onConfirm={()=>state.startVmOperation("vm_start")}>
        将重新建立反向隧道。如果 VM 已停止，也会启动 VM。完成后会刷新本地状态。
      </Confirm>}
      {!unavailable && <button disabled={busy} onClick={()=>refresh()}><RefreshCw/>重新检查本地状态</button>}
    </div>}
  </div>;
}

const phases = ["启动与隔离", "公网出口", "Firefox WebRTC"];
function Inspection({state}) {
  const job = state.inspection;
  if (!job) return <p className="vm-result"><CircleHelp/><strong>最近一次全面检查</strong>本页尚未检查</p>;
  if (job.running) return <div className="vm-progress" role="status">
    {phases.map((name,i)=><span key={name} aria-current={job.stage===i ? "step" : undefined}>
      {job.stage > i ? <CircleCheck/> : job.stage === i ? <LoaderCircle className={css.spinner}/> : i+1} {name}
    </span>)}
    <small>{job.cancelled ? "等待当前请求结束，不再继续" : "正在检查"}</small>
  </div>;
  const tone = job.stale ? "history" : job.tone;
  const Icon = tone==="pass" ? CircleCheck : tone==="fail" ? CircleAlert : CircleHelp;
  const outcome = job.tone==="fail" ? "未通过" : job.cancelled ? "已中止" :
    job.tone==="pass" ? "通过" : job.tone==="observed" ? "未见 IP 暴露，UDP 阻断待确认" : "未确认";
  const report = {...state, lastSample:job.exit, firefoxAudit:job.audit, busy:"", opRunning:job.stale};
  return <DetailDialog title="全面检查详情" trigger={
    <button type="button" className="vm-result" data-outcome={tone}>
      <Icon data-tone={tone}/><strong>最近一次全面检查</strong><Clock value={job.at}/>
      <span role="status" data-tone={tone}>{job.stale && "历史结果 · "}{job.note}</span>
      <span>检查详情<ChevronRight/></span>
    </button>}>
    <div className="vm-history" data-tone={tone}>
      <div className="vm-verdict">
        <Icon aria-hidden="true"/>
        <strong>{job.stale ? "历史结果 · 请重新检查" : outcome==="未确认" ? "结果未确认" : job.tone==="observed" ? outcome : "检查"+outcome}</strong>
        <time dateTime={job.at}>{time(job.at)}</time>
      </div>
      <p>{job.note}</p>
      <ol>{phases.map((name,i)=><li key={name}>
        <b>{name}</b>
        <span data-tone={i===job.stage ? tone : i===0 && job.results[0] && !job.ready ? "unknown" : undefined}>
          {job.results[i] || (i===job.stage ? outcome : "未执行")}
        </span>
      </li>)}</ol>
      {job.ready && <small>启动核验于 {time(job.ready)} · 有效期最多 3 分钟，启动时会重新核验。</small>}
    </div>
    {job.exit && <section className="vm-report"><h3>本次出口明细</h3><ExitReport state={report}/></section>}
    {job.audit && <section className="vm-report vm-firefox"><h3>Firefox 检测明细</h3><FirefoxReport state={report}/></section>}
  </DetailDialog>;
}

export default function VMHome({env, initial, state, refresh, busy, setLaunching, refreshInstances}) {
  const item = state.readiness.item || initial;
  const stopped = !state.localError && state.local?.checks?.vm?.status === "stopped";
  const running = !state.localError && state.local?.checks?.vm?.status === "pass" && !state.opRunning && !state.opSubmitting;
  const incomplete = !state.recordError && ["failed","action_required","running"].includes(item.state);
  const allowed = !incomplete && !item.control_blocked && !item.record_error && !state.recordError && state.canControl;
  const disabled = !running || !allowed || busy || !state.readiness.canVerify;
  const exitFailed = running && state.lastSample?.status==="fail" && !expired(state.lastSample);
  const launch = allowed && showVMCommand(state);
  const tunnelDown = running && ["tunnel_agent","tunnel_listener"].some(key=>state.local.checks[key]?.status==="fail");
  const verified = state.readiness.loaded && allowed && item.state==="complete" && typeof item.verified_at==="string" &&
    Number.isFinite(Date.parse(item.verified_at)) && item.verified_at;
  const version = state.readiness.loaded && allowed && item.state==="complete" && /^\d+\.\d+\.\d+$/.test(item.deployed_version) && item.deployed_version;
  const job = state.inspection;
  const ctl = "~/DevTools/state/"+env+"-vm/ctl.sh ";
  return <>
    {simulation && <p className="vm-muted vm-guide" role="status">{stopped ? "请先启动 VM，再进行全面检查。" : simulation.fault==="tunnel" ?
      "已模拟隧道断开。将场景切回正常运行即可恢复。" : "选择「全面检查」体验三步检测。"}</p>}
    {item.rebind_error && <p className="incident" role="alert">{item.rebind_error}</p>}
    {incomplete && <div className="incident vm-incomplete" role="alert">
      <CircleAlert/><strong>{item.state==="running" ? "部署中" : "上次部署未完成"}</strong>
      <span>验收完成后才能启动 Claude Code。</span>
      <Link className={css.primary} to={"/deploy/"+env}>{item.state==="running" ? "查看部署进度" : "继续部署"} <ArrowRight/></Link>
    </div>}
    {!incomplete && !state.recordError && <div className="vm-pair">
      <Exit state={state} disabled={disabled || state.isolationWarning} verified={verified} stopped={stopped}/>
      <section className="vm-card vm-start" aria-label="Claude Code">
        <header><i><Terminal/></i><div><h2>Claude Code</h2>
          {version && <p>上次部署版本 {version}</p>}
        </div></header>
        {!launch && (stopped || tunnelDown) && <div className="vm-preflight">
          <div><span><Server aria-hidden="true"/>VM 状态</span><strong>{stopped ? "已停止" : "运行中"}</strong></div>
          <div><span><Route aria-hidden="true"/>反向隧道</span>{stopped ? <strong>待启动后检查</strong> :
            <strong data-tone="fail"><CircleAlert/>连接异常</strong>}</div>
        </div>}
        {launch && <div className="vm-preflight">
          <div><span><Terminal aria-hidden="true"/>客机命令</span><strong data-tone="pass"><CircleCheck/>版本已核验</strong></div>
          <div><span><Globe2 aria-hidden="true"/>公网出口</span>
            {state.busy==="probe" ? <strong>正在检测…</strong> : exitFailed ? <strong data-tone="fail"><CircleAlert/>检测未通过</strong> :
              exitMatches(state.lastSample,state.local) ? <strong data-tone="pass"><CircleCheck/>与预期一致</strong> :
              <strong>启动时核验</strong>}
          </div>
        </div>}
        {launch && exitFailed && state.busy!=="probe" && <p role="alert" className="vm-warning"><CircleAlert aria-hidden="true"/>请核对连接，重新检测出口后再启动。</p>}
        {launch ? <StartClaude kind="vm" name={env} command={ctl+"claude"} disabled={disabled || exitFailed} onBusy={setLaunching}>
          <p>在终端启动 Claude Code，按提示登录。另开终端运行下面的命令，在客机 Firefox 打开授权链接。</p>
          <Command value={ctl+"browser"}/>
          <p>在 Claude Code 中用 /status 确认账号。版本检查不验证登录状态。</p>
        </StartClaude> : <p role="status">{state.localError ? "无法读取本机状态，请刷新重试。" :
          state.local?.checks?.vm?.value==="Broken" ? "VM 状态异常，请检查实例后刷新。" :
          state.powerAction === "cleanup" ? "隧道开关仍开启或本实例还有服务在运行。请在页面顶部选择「再次停止」。" :
          stopped ? "在页面顶部选择「启动 VM」，再检查环境。" :
          tunnelDown ? "请先检查宿主代理，再到下方「网络连接」恢复隧道。" :
          !item.managed ? "旧实例请从原控制目录启动 Claude Code。" :
          state.readiness.checking ? "正在核验启动条件…" :
          item.readiness==="failed" ? "上次启动核验未通过。请核对环境后重新全面检查。" :
          busy || !state.local ? "正在更新状态…" : "启动条件未确认，请检查下方环境状态。"}</p>}
      </section>
    </div>}
    <section className="vm-card vm-health" aria-label="环境状态">
      <header><h2 id="vm-health-title" tabIndex={-1}>环境状态</h2>
        {state.local?.checked_at && <small><Clock value={state.local.checked_at}/> {state.localError ? "上次采集" : "本地采集"}</small>}
        {job?.running ? <button type="button" className="quiet" disabled={job.cancelled} onClick={state.cancelInspection}>
          {job.cancelled ? "正在中止…" : "中止后续检查"}</button> :
          !incomplete && <Confirm title="全面检查" trigger={<><Activity/>全面检查</>} action="开始检查"
            disabled={disabled} onConfirm={()=>{state.inspect();requestAnimationFrame(()=>document.getElementById("vm-health-title")?.focus());}}>
            {simulation ? "依次模拟启动条件、出口和 Firefox 隔离检查，每步约 1.5 秒。不会联网或打开真实浏览器。" :
              "先核验启动条件和隔离，再联网核对出口。匹配后使用客机 Firefox 检查 WebRTC，必要时临时启动并关闭浏览器。IPinfo、备用检测服务和 Google STUN 可见连接来源。实例保留最近一次出口样本，已启用的信誉检查也会联网。中止只会停止后续检查。"}
          </Confirm>}
      </header>
      {state.readiness.error && state.readiness.error!==job?.note && <p role="alert" className="problem">{state.readiness.error}</p>}
      {job?.running && <Inspection state={state}/>}
      {running ? <div className="vm-groups">
        {groups.map(group=><LocalGroup key={group[1]} group={group} state={state} busy={busy} refresh={refresh} canRepair={allowed} managed={item.managed}/>)}
      </div> : <p className="vm-muted">{stopped ? "VM 已停止，启动后可检查客机状态。" :
        state.localError ? "本地状态无法确认，请刷新重试。" : state.opRunning ? "等待启停完成…" :
        state.local ? "VM 运行状态未确认，请刷新本地状态。" : "正在读取本地状态…"}</p>}
      {!job?.running && !incomplete && <Inspection state={state}/>}
    </section>
    <div className={css.footLinks}>
      {verified && <small>上次部署验收通过 · {time(verified)}</small>}
      {state.readiness.loaded && item.managed && !busy && !state.recordError && canRebind(item) &&
        <Link className={css.link} to={"/deploy/"+env} state={{rebind:env}}>重新选择首跳<ArrowRight/></Link>}
      {!simulation && item.managed && !state.recordError && !item.record_error && item.state!=="running" &&
        <Maintenance disabled={busy || !state.readiness.loaded || !state.readiness.item} kind="vm" name={env} running={running} refresh={()=>{refreshInstances?.();refresh();}}/>}
    </div>
  </>;
}
