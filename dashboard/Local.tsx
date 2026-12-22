import {Link, useLocation} from "react-router";
import {GlassButton} from "./liquid-glass/glass-button";
import { PracticeLink, fieldOptics, DeployAction, ExampleLanding, FirstHop, Landing, NodePicker, TaskProgress, RouteSummary, type Subscription } from "./Deployment";
import { useExitProbe, type Exit } from "./useExitProbe";
import { routePrompt, hostNameError, hostAction, preferExisting } from "./request";
import Picker from "./Picker";
import {GlassTabs} from "./liquid-glass/glass-tabs";
import {GlassInput} from "./liquid-glass/glass-input";
import { Command, Help, StartClaude, useNavigationLock } from "./Care";
import Maintenance from "./Maintenance";
import { useEffect, useLayoutEffect, useRef, useState } from "react";
import {createAlertDialogController, GlassDialog, GlassDialogContent, GlassDialogTitle, GlassDialogDescription, GlassDialogClose, GlassDialogTrigger, GlassDialogFooter} from "./liquid-glass/glass-dialog";
import {DetailDialog} from "./VMHome.jsx";
import Globe from "./Globe.jsx";
import { Clock } from "./components.jsx";
import { hostCheckState, hostGroupIssue, exitRegion, hostExitStatus, hostLaunchIssue, canChangeHostHandler, hostDeploymentComplete, hostNeedsDeployment, previousExit, rememberExit } from "./panel.js";
import { Box, Clock3, ArrowLeft, CircleAlert, CircleCheck, CircleHelp, Globe2, MapPin, Plus, Terminal, ChevronRight, LoaderCircle, RefreshCw, ShieldCheck } from "lucide-react";
import { api, simulation, stages, watchHost, type HostSample, type DeploymentState, type Progress } from "./api";
import { demoEnv } from "./simulation.js";
import css from "./Console.module.css";

interface Status { quit_required?:boolean; early?:boolean; reload_required?:boolean; state: DeploymentState; name?: string; step?: string; steps?:Progress["steps"]; message?: string; record_error?: boolean }
interface Host {
  kind: "ny" | "managed";
  name: string;
  ready: boolean;
  resume: boolean;
  saved: boolean;
  external?:boolean;
  port?:number;
  canCancel?:boolean;
  recover?:boolean;
  missing?:string[];
  cliSource?:string;
  entryVersion?:string;
  installHint?:string;
  retired?: boolean;
  launcher?: string;
  default: boolean | null;
  restore?: boolean;
  online: boolean | null;
  revision?: number;
  ipv4State?: "pass" | "fail";
  ipv6State?: "observed" | "fail" | "unknown";
  ipv6Probe?: string;
  networkMessage?: string;
  exit?:Partial<Exit>;
  location_mismatch?:boolean;
  checks: Record<string, boolean | null>;
  last?: Status;
}
interface Preview extends Partial<Exit> {
  message?:string;
  action: "install" | "reload" | "listener" | "publish" | "reserve";
  manual?: string;
  needs?: string[];
  differences?: string[];
  guidance?: string[];
  group?: string;
  first?: string;
  ticket?: string;
  maintenance: boolean;
  relaunch: boolean;
  cloned?: boolean;
  new_listener_list?: boolean;
  package?: string;
  port?: number;
  tun?: boolean;
  ipv6?: boolean;
  missing: {name:string; source:string; destination:string}[];
}
interface Options { saved?:boolean; subscriptions?:Subscription[]; groups?: {label:string; value:string}[]; dependencies?: boolean }
interface Access {notice:string; dependencies:boolean; rules:string[]; ruleOrder:boolean; listeners:{label:string;value:string}[]}
interface Switch {ticket:string; before:string; after:string}
const labels: Record<string, string> = {
  cli:"指定版本 CLI", entry:"入口与工具路径", account:"专用账号目录", app:"浏览器入口", webrtc:"浏览器防护", listener:"专用连接",
  ipv6_config:"生效配置禁用 IPv6", network:"主机网络启动检查", core_file:"内核文件", group:"代理组当前选择", mode:"规则模式",
  reject:"防直连规则", tun:"TUN 已开启", ipv6:"代理禁用 IPv6", dns_ipv6:"代理 DNS 禁用 IPv6",
};
const state = (h: Host) => h.kind === "ny" ?
  (!h.saved ? "配置待核对" : !h.ready ? "入口待核对" : "已识别入口") :
  h.last?.record_error ? "部署记录异常" : !hostDeploymentComplete(h) ? "部署未完成" :
  h.retired ? "入口已移除" : !h.saved ? "待继续" : !h.ready ? "入口待核对" :
  h.last?.state==="complete" ? "上次部署完成" : "已识别入口";

export const shouldResetHostScroll = (wasCompact: boolean, compact: boolean) => !wasCompact && compact;

export function describeHostCard(h: Host) {
  const ny = h.kind === "ny";
  const status = state(h);
  const complete = hostDeploymentComplete(h);
  const resumable = !ny && hostNeedsDeployment(h);
  const title = ny ? "原装 NY" : h.name;
  const kindLabel = ny ? "原装环境" : "受管环境";
  const isDefault = !ny && h.default === true;
  const tone: "ready" | "attention" | "error" | "retired" = ny
    ? (!h.saved || !h.ready ? "attention" : "ready")
    : h.last?.record_error ? "error"
    : !complete ? "attention"
    : h.retired ? "retired"
    : !h.saved || !h.ready ? "attention"
    : "ready";
  const attention = tone === "attention" || tone === "error";
  const summary = ny
    ? (!h.saved ? "未能安全读取原配置，不修改原文件" : !h.ready ? "已识别原配置，入口或权限待核对" : "保留原账号与专用 Chrome，不修改原配置")
    : h.last?.record_error ? "部署记录无法安全读取，请先核对异常说明"
    : !complete ? (resumable ? "上次部署未完成，进入核对原因后可继续部署" : "上次部署未完成，进入核对进度与异常说明")
    : h.retired ? "已移除启动入口，保留独立账号目录与浏览器资料"
    : !h.saved ? (resumable ? "尚未完成配置写入，进入核对后可继续接入" : "尚未完成配置写入，进入核对现有记录与依赖")
    : !h.ready ? (resumable ? "入口或依赖待核对，进入核对后可继续部署" : "入口、应用登记或依赖待核对，进入查看检查明细")
    : h.external ? "使用独立账号目录和专用 Chrome，引用已有专用代理" : "使用独立账号目录和专用 Chrome";
  const actionLabel = ny ? (attention ? "查看核对项" : "查看状态")
    : tone === "error" ? "查看异常"
    : resumable ? "查看并继续"
    : tone === "retired" || !complete || !h.saved ? "查看详情"
    : attention ? "查看核对项"
    : "进入查看";
  return {title, kindLabel, readonly: ny, isDefault, status, tone, attention, summary, actionLabel};
}

function HostCards({hosts, current, onSelect, disabled}: {
  disabled:boolean;
  hosts: Host[];
  current?: Host;
  onSelect: (name: string) => void;
}) {
  return <EnvironmentCards label="主机环境" cards={hosts.map(host=>({host,meta:describeHostCard(host)}))}
    current={current?.name} disabled={disabled} onSelect={onSelect}/>;
}

export function EnvironmentCards({label, cards, current, onSelect, disabled}: {
  label:string;
  cards:{host:{kind:string; name:string; running?:boolean}; meta:ReturnType<typeof describeHostCard>}[];
  current?:string;
  onSelect:(name:string)=>void;
  disabled?:boolean;
}) {
  const compact = !!current;
  const title = label === "VM 环境" ? " VM 环境" : label;
  const railRef = useRef<HTMLDivElement>(null);
  const wasCompact = useRef(compact);
  const attentionCount = cards.filter(c => c.meta.attention).length;
  const countKind = cards.length === 2 ? "two" : cards.length === 3 ? "three" : "many";

  useLayoutEffect(() => {
    const resetScroll = shouldResetHostScroll(wasCompact.current, compact);
    wasCompact.current = compact;
    if (!compact) return;
    if (resetScroll && window.scrollY > 0) window.scrollTo(0, 0);
    const rail = railRef.current;
    if (!rail) return;
    const activeBtn = rail.querySelector<HTMLElement>('[aria-pressed="true"]');
    if (!activeBtn) return;
    const reveal = () => {
      if (rail.scrollWidth <= rail.clientWidth + 1) return;
      const left = activeBtn.offsetLeft;
      const right = left + activeBtn.offsetWidth;
      if (left < rail.scrollLeft || right > rail.scrollLeft + rail.clientWidth) {
        rail.scrollLeft = Math.max(0, left - (rail.clientWidth - activeBtn.offsetWidth) / 2);
      }
    };
    reveal();
    const resize = new ResizeObserver(reveal);
    resize.observe(rail);
    resize.observe(activeBtn);
    return ()=>resize.disconnect();
  }, [compact, current, cards.length]);

  return <section className={css.hostDeck} data-mode={compact ? "compact" : "stage"} data-count={countKind}
    aria-label={(compact ? "切换" : "选择")+title}>
    <div className={css.hostDeckHead}>
      {compact ? <span className={css.hostDeckTitle}>切换{title}</span> :
        <h2 className={css.hostDeckTitle}>打开哪个{title}？</h2>}
      <span className={css.hostDeckMeta}>
        <span>共 {cards.length} 个环境</span>
        {attentionCount > 0 && <span className={css.hostDeckAttention}>
          <CircleAlert aria-hidden="true"/>{attentionCount} 个待处理
        </span>}
      </span>
    </div>
    <div className={css.hostDeckGrid} ref={railRef}>
      {cards.map(({host: h, meta}) => {
        const active = current === h.name;
        const StatusIcon = h.running ? Clock3 : meta.tone === "ready" ? CircleCheck : meta.tone === "retired" ? CircleHelp : CircleAlert;
        return <button key={h.kind + ":" + h.name} type="button" className={css.hostCard}
          aria-pressed={active} data-kind={h.kind} data-tone={meta.tone} data-default={meta.isDefault || undefined}
          disabled={disabled} onClick={() => !active && onSelect(h.name)}>
          <span className={css.hostCardTop}>
            <span className={css.hostCardType}>
              <span className={css.hostCardIcon} aria-hidden="true">
                {h.kind === "ny" ? <ShieldCheck/> : h.kind === "vm" ? <Box/> : <Terminal/>}
              </span>
              <span className={css.hostCardKind}>{meta.kindLabel}</span>
              {meta.readonly && <span className={css.hostCardChip}>只读</span>}
              {meta.isDefault && <span className={css.hostCardChip} data-role="default">默认入口</span>}
            </span>
            <span className={css.hostCardStatus} data-tone={meta.tone}>
              <StatusIcon aria-hidden="true"/><span>{meta.status}</span>
            </span>
          </span>
          <span className={css.hostCardBody}>
            <span className={css.hostCardNameRow}>
              <strong className={css.hostCardName}>{meta.title}</strong>
              {compact && (active ? <span className={css.hostCardActive}>当前</span> :
                <span className={css.hostCardSwitch} aria-hidden="true"><ChevronRight/></span>)}
            </span>
            {!compact && <span className={css.hostCardDesc}>{meta.summary}</span>}
          </span>
          {!compact && <span className={css.hostCardAction}>{meta.actionLabel}<ChevronRight aria-hidden="true"/></span>}
        </button>;
      })}
    </div>
  </section>;
}

export function resolveHostView<T extends {kind: "ny" | "managed"; name: string}>(
  hosts: T[] | undefined,
  {selected, statusName, running, editing, adding, needsDeployment}: {
    selected: string;
    statusName?: string;
    running: boolean;
    editing: boolean;
    adding: boolean;
    needsDeployment: (host: T) => boolean;
  },
) {
  const list = hosts ?? [];
  const managed = list.filter(h => h.kind === "managed");
  const original = list.find(h => h.kind === "ny");
  const ordered = [...managed, ...(original ? [original] : [])];
  const current =
    selected ? list.find(h => h.name === selected) :
    (statusName ? managed.find(h => h.name === statusName) : undefined) ??
    (managed.length === 1 ? managed[0] : !managed.length && list.length === 1 ? list[0] : undefined);
  const creating = !!hosts && ((!list.length && !selected) || adding);
  const configuring = !running && (creating || (editing && !!current && current.kind === "managed" && needsDeployment(current)));
  return {managed, original, ordered, current, creating, configuring};
}

function useHosts(revision:number) {
  const [hosts, setHosts] = useState<Host[]>();
  const [latest,setLatest] = useState({revision:-1,readAt:""});
  const [refreshing, setRefreshing] = useState(false);
  const [status, setStatus] = useState<Status>();
  const [error, setError] = useState("");
  useEffect(() => {
    const controller = new AbortController();
    const {signal} = controller;
    let timer:number;
    setRefreshing(true);
    async function load() {
      try {
        const progress = await api<Status>("local/status", {}, signal);
        if (signal.aborted) return;
        if (progress.state === "running") timer = window.setTimeout(load, 1000);
        else {
          const result = await api<{hosts:Host[]}>("local/list", {}, signal);
          if (signal.aborted) return;
          setLatest({revision,readAt:new Date().toISOString()});
          setHosts(result.hosts.map(h=>hostDeploymentComplete(h) ? h : {...h,ready:false}));
        }
        setStatus(progress);
        setError("");
      } catch(e) {
        if (signal.aborted) return;
        setError((e as Error).message + " 将自动重试，也可手动刷新。");
        timer = window.setTimeout(load, 2500);
      } finally {
        if (!signal.aborted) setRefreshing(false);
      }
    }
    load();
    return () => {controller.abort(); clearTimeout(timer);};
  }, [revision]);
  return {hosts, status, error, setStatus, refreshing, readAt:latest.revision===revision && !error ? latest.readAt : ""};
}

function NetworkHelp() {
  return <Help title="Clash 如何分流？">
    <p>专用入口经所选首跳连接 VPS。当前配置的扩展会在普通分流前拦截 Anthropic 相关域名和地址，避免从其他入口直连。不会自动切换 TUN 或 IPv6。</p>
    <RuleList />
  </Help>;
}

function RuleList() {
  const [rules, setRules] = useState("");
  return rules ? <Command value={rules}/> :
    <button type="button" className={css.link} onClick={()=>api<{rules:string[]}>("local/policy")
      .then(data=>setRules(data.rules.map(r=>"- "+r).join("\n"))).catch(()=>setRules("无法读取规则清单，请刷新。"))}><ShieldCheck/>查看所需规则</button>;
}

function CancelReservation({name,refresh,busy,setBusy}:{busy:boolean;setBusy:(busy:boolean)=>void;name:string;refresh:()=>void}) {
  const [plan,setPlan] = useState<{ticket:string;changes:string[]}>();

  const [error,setError] = useState("");
  async function submit() {
    if (busy) return;
    setBusy(true); setError("");
    try {
      if (!plan) setPlan(await api("maintenance/preview",{kind:"reservation",name,remove:true}));
      else {
        await api("maintenance/apply",{ticket:plan.ticket,confirmed:true});
        refresh();
      }
    } catch(e) {setError((e as Error).message); setPlan(undefined);}
    finally {setBusy(false);}
  }
  return <GlassDialog alert open={!!plan} dismissible={!busy} onOpenChange={open=>{if(!open) setPlan(undefined);}}>
    <GlassDialogTrigger asChild>
      <GlassButton className="quiet" disabled={busy} onClick={submit}>预览取消预留</GlassButton>
    </GlassDialogTrigger>
    {error && <p role="alert">{error}</p>}
    <GlassDialogContent solid className="panel-dialog" initialFocus=".keep">
      <GlassDialogTitle>取消 {name} 的预留？</GlassDialogTitle>
      <div className={css.dialogBody}>
        <GlassDialogDescription>若已在其他配置中使用此端口，请保留预留。</GlassDialogDescription>
        <ul>{plan?.changes.map(c=><li key={c}>{c}</li>)}</ul>
      </div>
      <GlassDialogFooter>
        <GlassDialogClose disabled={busy} className="keep">保留预留</GlassDialogClose>
        <GlassButton material="tinted" className={css.danger} disabled={!plan || busy} onClick={submit}>确认取消预留</GlassButton>
      </GlassDialogFooter>
    </GlassDialogContent>
  </GlassDialog>;
}

function Recovery({row,readAt,resume,refresh,busy,setBusy}:{busy:boolean;setBusy:(busy:boolean)=>void;row:Host;readAt:string;resume:()=>void;refresh:()=>void}) {
  const last=row.last;
  const step=last?.steps?.find(s=>s.state===last.state);
  return <section className={css.card+" "+css.hostStatus}>
    <div className={css.heading}><h2>{row.name} · {state(row)}</h2><small>最近读取 <Clock value={readAt}/></small></div>
    {last?.record_error ? <p role="alert">{last.message}</p> :
      last && !hostDeploymentComplete(row) && <>
        <h3>{last.state==="failed" ? "上次部署失败" : last.state==="running" ? "上次进度需复核" : "等待操作"} · {step?.label || last.step || "继续部署"}</h3>
        <p>{last.message || step?.message}</p>
        {!!last.steps?.length && <details><summary>上次任务详情</summary>
          <ol>{last.steps.map(s=><li key={s.id}>{s.label} · {stages[s.state]} {s.message}</li>)}</ol>
        </details>}
      </>}
    {row.saved && last?.state==="failed" && <p>本次检查{row.checks.app ? "确认应用已登记" : "未确认应用登记"}。仍须继续部署，重新核验出口后才能启动或接管系统链接。</p>}
    {row.installHint && <p className={css.gate}>{row.installHint}</p>}
    {row.resume && !row.saved && <p>已保留端口 {row.port}。{last?.quit_required ? "配置尚未写入。请完全退出 Clash Verge，再继续部署并确认维护。" : row.canCancel ? "可继续手动接入，也可预览取消预留。" :
      row.external ? "请恢复原专用监听后重新核验。" : "请重载原配置后继续，核对原连接。暂时无法继续时可保留记录，另名新建。"}</p>}
    {!last?.record_error && !row.resume && !row.installHint && <p>请核对原配置、入口和权限。不会覆盖现有文件。</p>}
    <div className={css.buttons}>
      {row.canCancel && !last?.record_error && <CancelReservation busy={busy} setBusy={setBusy} name={row.name} refresh={refresh}/>}
      {hostNeedsDeployment(row) && <GlassButton material="tinted" className={css.primary} disabled={busy} onClick={resume}>继续部署</GlassButton>}
    </div>
  </section>;
}

const groups = [
  {title:"专用入口与命令", Icon:Terminal, keys:["cli","entry","app"], items:["主机应用与命令","专用入口","命令环境隔离"]},
  {title:"代理与防直连", Icon:Globe2, keys:["network","listener","core_file","group","mode","reject","tun","ipv6","dns_ipv6"], items:["本机 IPv6 默认路由"]},
  {title:"浏览器与账号隔离", Icon:ShieldCheck, keys:["account","webrtc"], items:["专用资料与账号目录","Chrome 实际启动参数"]},
];
const evidenceLabels:Record<string,string> = {pass:"通过",fail:"未通过",unknown:"无法确认",missing:"未找到",untested:"未检查",
  restricted:"权限受限，未核实",found:"已发现",absent:"未发现",review:"需注意",manual:"需手动核对"};

function HostGroups({row,observed,readAt,refresh,maintain,busy}:{busy:boolean;row:Host;observed?:HostSample;readAt:string;refresh:()=>void;maintain:()=>void}) {
  const ny=row.kind==="ny";
  return <section className="vm-card vm-health" aria-label="环境状态">
    <header><h2>环境状态</h2><small>本机检查 · {readAt ? <Clock value={readAt}/> : "暂未取得结果"}</small>
      {row.ready && (busy ? <span className={css.waitingLink}>操作结束后可检查出口与浏览器</span> : <Link className={css.link} to={"/accept/host/"+row.name}>出口与浏览器检测<ChevronRight/></Link>)}</header>
    <div className={"vm-groups "+css.hostGroups}>{groups.map(({title,Icon,keys,items},index)=>{
      const checks = (ny && !index ? [] : keys).map(key=>({title:labels[key],state:hostCheckState(row.checks,key)}));
      if (index===1 && "ipv6_config" in row.checks) {
        const disabled=row.checks.ipv6_config;
        checks.push({title:labels.ipv6_config,state:disabled==null ? "unknown" : disabled ? "pass" : "fail"});
      }
      for (const name of items) {
        const item = observed?.items.find(i=>i.title===name);
        checks.push({title:name,state:item?.state ?? (observed ? "unknown" : "untested")});
      }
      if (!index && !ny) checks.push({title:"启动命令",state:!readAt ? "untested" : !row.launcher?.trim() ? "missing" : row.checks.entry ? "found" : "unknown"});
      const restricted=checks.some(i=>i.state==="restricted");
      const issue=hostGroupIssue(checks);
      const failed=issue && ["fail","missing"].includes(issue.state);
      const summary=restricted ? "运行检查通过" : !index && ny ? "静态核对通过" : index===2 ? "配置正常" : "本机正常";
      const tone=failed ? "fail" : issue ? "unknown" : "pass";
      const StatusIcon=failed ? CircleAlert : issue ? CircleHelp : CircleCheck;
      const hint=!readAt ? "尚未取得当前检查结果。" :
        issue?.state==="untested" && !row.ready ? "入口尚未就绪，恢复后请重新读取。" :
        index===0 ? ny ? (issue?.title==="命令环境隔离" && issue.state==="unknown" ?
          "无法匹配已审脚本版本，请核对原入口的变量过滤和代理设置。" : "请核对原装入口的启动行、执行权限和应用安装情况。") : row.installHint ||
          (row.checks.cli===false ? "请刷新状态，核对指定版本 CLI 的安装位置和冲突。" : "请核对入口与目录权限，刷新后再试。") :
        index===1 ? (row.checks.network!==true && (row.networkMessage || observed?.problem)) || "请核对 Clash Verge 的生效配置与运行状态。" :
        "请核对专用资料目录权限和 WebRTC 防护。启动参数异常时先完全退出专用 Chrome。";
      return <div className="vm-local host-checks" key={title}>
        <DetailDialog title={title} trigger={
          <button type="button" className="vm-group"><i><Icon/></i><strong>{title}</strong>
            <span>{issue?.title || (restricted ? "内核文件因权限受限未核实" : index===2 && checks.some(i=>i.state==="untested") ? "Chrome 参数未检查" : "查看明细")}</span>
            <b data-tone={tone}><StatusIcon/>{issue ? evidenceLabels[issue.state] : summary}</b><ChevronRight aria-hidden="true"/>
          </button>}>
          <p className="report-summary">{row.name} · {readAt ? <>本机检查 <Clock value={readAt}/></> : "尚无本机读数"} · 不代表实际业务流量</p>
          {checks.map(item=><section key={item.title} className="vm-evidence" data-problem={["fail","missing","unknown","review"].includes(item.state)}>
            <h3>{item.title}</h3><span data-tone={["fail","missing"].includes(item.state) ? "fail" :
              ["pass","found"].includes(item.state) ? "pass" : "unknown"}>{evidenceLabels[item.state] || "无法确认"}{item.title==="Chrome 实际启动参数" && item.state==="untested" && " · 未采集运行参数"}</span>
          </section>)}
          {!index && ny && <p>静态核对启动行和已审脚本摘要，范围包括变量过滤、专用目录和代理设置。未执行原装脚本。</p>}
          {index===1 && row.checks.network===true && row.networkMessage && <p>{row.networkMessage}</p>}
          {issue && <p>{hint}</p>}
        </DetailDialog>
        {issue && !!readAt && (index===0 || row.ready || issue.state!=="untested") && <div className="vm-advice"><p>{hint}</p>
          {index===0 && !ny && row.resume && row.saved ? <button type="button" disabled={busy} onClick={maintain}>维护与文件位置</button> :
            <button type="button" disabled={busy} onClick={refresh}><RefreshCw/>重新读取</button>}
        </div>}
      </div>;
    })}</div>
  </section>;
}

function Detail({host,readAt,refresh,resume,onBusy}:{onBusy:(busy:boolean)=>void;host:Host;readAt:string;refresh:()=>void;resume:()=>void}) {
  const [active,setActive] = useState<Host & {verifiedAt:string}>();
  const [observed,setObserved] = useState<HostSample>();
  const [canVerify,setCanVerify] = useState(false);
  const [checkedAt,setCheckedAt] = useState("");
  const [confirmed,setConfirmed] = useState(false);
  const [change,setChange] = useState<Switch & {generation:number}>();
  const [maintenance] = useState(()=>createAlertDialogController());
  const [disconnected,setDisconnected] = useState(false);
  const [message,setMessage] = useState("");
  const [pending,setAction] = useState("");
  const [launching,setLaunching] = useState(false);
  const sequence=useRef(0);
  const watcher=useRef<ReturnType<typeof watchHost>>(null);
  useLayoutEffect(()=>{
    if (!host.ready && !host.restore) return;
    const watch=watchHost(host.name,(sample,confirmed,canVerify)=>{
      setCanVerify(canVerify);
      setObserved(sample);
      if (sample || confirmed) setDisconnected(!sample);
      if (!sample && confirmed) setActive(undefined);
      setCheckedAt(sample ? new Date().toISOString() : "");
      setConfirmed(confirmed);
    },revision=>{
      sequence.current++;
      setChange(undefined);
      setActive(old=>old?.online===false && (revision===undefined || revision===old.revision) ? old : undefined);
    },host.ready);
    watcher.current=watch;
    return ()=>{sequence.current++;watch.stop();watcher.current=null;};
  },[host.name,host.ready,host.restore]);
  const [cancelling,setCancelling]=useState(false);
  const busy=!!pending || launching || cancelling;
  useNavigationLock(busy);
  useLayoutEffect(()=>{
    onBusy(busy);
    return ()=>onBusy(false);
  },[busy,onBusy]);
  const ny=host.kind==="ny";
  const row = host.ready ? {...host,checks:observed?.checks ?? {},networkMessage:observed?.notice,
    cliSource:observed?.checks.cli ? host.cliSource : undefined,
    entryVersion:observed?.checks.entry ? host.entryVersion : undefined} : host;
  const complete=host.saved && hostDeploymentComplete(row);
  const waiting=host.ready && !confirmed && (!observed || !!observed.problem);
  const issue=waiting ? "正在复核本机状态，暂缓启动…" : host.ready && !observed ? "无法连接本机服务，请运行 asvm 重新打开控制台。" : hostLaunchIssue(row,observed);
  const command=row.launcher && ('"' + row.launcher.replace(/["$`\\]/g, "\\$&") + '"');
  const sample=previousExit("host/"+host.name);
  // A failed probe revokes the earlier epoch itself. Show its receipt even before the observer catches up.
  const result=active?.online===false || (observed && active?.revision===observed.revision) ? active : undefined;
  const entryChecked=!!row.launcher?.trim() && observed?.items.some(i=>i.title==="专用入口" && i.state==="pass");
  const canChange=!disconnected && (!host.ready || !!observed) && canChangeHostHandler(row) && (row.default || entryChecked);
  async function act(action:"verify"|"link-preview"|"link") {
    if (busy || (action==="verify" ? !canVerify : !canChange)) return;
    const request=sequence.current;
    if (action==="link" && change?.generation!==request) return;
    setAction(action); setMessage("");
    try {
      if (action === "verify") {
        setActive(undefined);
        const fresh=await watcher.current?.verificationSample();
        if (!fresh || document.hidden || request!==sequence.current) {
          setMessage("本机状态已变化或无法确认，未联网。请重新检测。");
          return;
        }
        const result = await api<Host>("local/verify",{name:host.name,confirmed:true,location:true});
        if (request!==sequence.current || (result.online && result.revision!==fresh.revision)) {
          setMessage("环境已变化，本轮结果已作废。请重新检测。");
          return;
        }
        if (result.exit) rememberExit("host/"+host.name, result.exit, "上次实测", result.location_mismatch);
        setActive({...result,verifiedAt:new Date().toISOString()});
        if (!result.online) {
          setChange(undefined);
          watcher.current?.afterFailure();
        }
      }
      if (action === "link-preview") {
        const plan=await api<Switch>("local/link-preview",{name:host.name,restore:row.default});
        if (request===sequence.current) setChange({...plan,generation:request});
      }
      if (action === "link") {
        await api("local/link",{ticket:change?.ticket,confirmed:true});
        refresh();
      }
    } catch(e) {
      if (action==="link-preview" && request!==sequence.current) return;
      setMessage((e as Error).message);
      setChange(undefined);
      const status=(e as {status?:number}).status;
      if (!status || status===503) {
        setDisconnected(true); setActive(undefined); setCanVerify(false);
        setObserved(undefined); setCheckedAt(""); setConfirmed(true);
      }
    } finally {setAction("");if(action==="link") setChange(undefined);}
  }
  const showExitPair = ny ? row.saved : complete;
  return <>
    {!ny && !complete && <Recovery busy={busy} setBusy={setCancelling} row={row} readAt={readAt} refresh={refresh} resume={resume}/>}
    {ny && !row.saved && <section className={"vm-card " + css.nyNotice} aria-label="原装 NY 环境">
      <div className={css.heading}>
        <h2>原装 NY 环境 · 配置待核对</h2>
        <small>最近读取 {readAt ? <Clock value={readAt}/> : "暂未取得结果"}</small>
      </div>
      <p>检测到原装 NY 入口，但未能安全读取其配置。本工具仅提供只读查看，不会修改或覆盖原有账号、浏览器和配置，请在原目录核对文件与权限后刷新状态。</p>
      {row.installHint && <p className={css.gate}>{row.installHint}</p>}
      {command && <div className={css.nyCommand}>
        <span>原装启动命令</span>
        <Command value={command}/>
      </div>}
    </section>}
    {showExitPair && <div className="vm-pair">
      <section className="vm-card vm-exit" aria-label="专用出口">
        <Globe meta={result?.exit?.meta ?? sample?.meta} historical={!result?.exit}/>
        <header><h2><Globe2/>专用出口</h2><span role="status" data-tone={pending==="verify" ? undefined : !result ? "history" :
          result.ipv4State==="fail" || result.ipv6State==="fail" ? "fail" : result.online && !result.location_mismatch ? "pass" : "warn"}>{pending==="verify" ? "正在检测" : hostExitStatus(result,sample)}</span></header>
        <div className="vm-address">
          <strong data-long={!sample || sample.egress_ip.includes(":")}>{pending==="verify" ? "正在检测…" : sample?.egress_ip || (result ? "未取得匹配地址" : "等待检测")}</strong>
          {pending==="verify" ? <small>正在核对专用代理的公网出口</small> : sample ? <>
            <span><MapPin/>{exitRegion(sample.meta) || "未取得匹配地区"}</span>
            <small>{sample.timezone || "未取得时区"}{!result?.exit && " · 历史读数"}</small>
          </> : <small>{!row.ready ? "入口未就绪，暂不能检测出口" : result ? "未取得本次出口信息，请核对连接后重试" : "手动点击检测后显示地址、地区和时区"}</small>}
        </div>
        <div className="vm-exit-actions">
          <GlassButton tint={.85} className="quiet" disabled={busy || !canVerify}
            aria-busy={pending==="verify"} onClick={()=>act("verify")}>
            <RefreshCw/>{pending==="verify" ? "检测中…" : "检测出口"}
          </GlassButton>
          {result && !result.exit && <small>本次检测 <Clock value={result.verifiedAt}/> · </small>}
          {sample && <small>{result?.exit ? "本次采样" : "上次采样"} <Clock value={sample.checked_at}/> · </small>}<small>手动联网访问 ipify 和 IPinfo</small>
        </div>
      </section>
      {ny ? <section className={"vm-card vm-start " + css.nyOverview} aria-label="原装 NY 环境">
        <header><i><ShieldCheck/></i><div><h2>原装 NY 环境</h2><p>{!row.ready ? "入口未就绪" :
          !observed ? confirmed ? "本机状态无法确认" : "正在核对本机状态…" :
          observed.problem ? "本机代理异常，请查看下方状态" :
          row.checks.network !== true ? "本机代理待核对" :
          "保留原账号、专用 Chrome 和启动命令"}</p></div></header>
        <div className={css.nySummary}>
          <p>可手动检测出口，不会修改原配置或系统链接。</p>
          {!row.ready && <p className={css.gate}>已识别原装配置，但入口脚本未就绪或未通过权限核对，请在原目录检查后刷新。</p>}
          {row.installHint && <p className={css.gate}>{row.installHint}</p>}
        </div>
        {command ? <div className={css.nyCommand}>
          <span>原装启动命令</span>
          <Command value={command}/>
        </div> : <p role="status" className={css.nyMuted}>未读取到原装启动命令，请核对原有入口脚本。</p>}
      </section> : <section className="vm-card vm-start" aria-label="Claude Code">
        <header><i><Terminal/></i><div><h2>Claude Code</h2><p>{row.retired ? "入口已移除" : !row.ready ? "入口未就绪" :
          !observed ? confirmed ? "本机状态无法确认" : "等待本机检查" : entryChecked ? "受管入口已核对" : "入口待核对"}</p></div></header>
        {!issue && command ? <code className={css.launchCommand}>{command}</code> : <p role="status">{issue}</p>}
        <StartClaude kind="host" name={row.name} command={issue ? "" : command || ""} disabled={busy || !!issue || !command} onBusy={setLaunching}>
          <p>在启动台搜索「Claude Chrome - {row.name}」，用专用 Chrome 打开授权链接。登录后用 /status 查看账号。</p>
        </StartClaude>
        {hostNeedsDeployment(row) && <GlassButton tint={.82} type="button" className="quiet" disabled={busy} onClick={resume}>继续部署</GlassButton>}
      </section>}
    </div>}
    {!ny && row.retired && <p className={css.hostNote}>名称和端口保留给原环境，不代表监听正在运行。账号与浏览器资料保留，可在维护中离线恢复入口。{row.missing?.length ? row.installHint : ""}</p>}
    {observed?.change && !result?.online && <p role="status" className={css.hostNote}>{observed.change}</p>}
    {result?.ipv6Probe && <p className={css.hostNote}>专用代理 IPv6 实测 · {result.ipv6Probe}</p>}
    {message && <p role="status" className={css.hostNote + " " + css.gate}>{message}</p>}
    {row.saved && <HostGroups busy={busy} row={waiting ? {...row,checks:{}} : row} observed={waiting ? undefined : observed}
      readAt={waiting ? "" : host.ready ? checkedAt : readAt} refresh={refresh} maintain={()=>maintenance.open()}/>}
    {!ny && row.external && <p className={css.hostNote}>仅引用已有专用代理，请在原配置中维护监听和落地节点。</p>}
    {!ny && (row.saved || row.default || row.installHint) && <section className={css.card+" "+css.hostStatus} aria-label="连接与维护">
      <div className={css.heading}><h2>系统链接</h2>
        {row.resume && row.saved && <Maintenance disabled={busy} kind="host" controller={maintenance} host={row} name={row.name} refresh={refresh}/>}
      </div>
      <p>{row.default === null ? "无法确认归属" : row.default ? "当前接收 claude-cli:// 链接" : "当前未接管 claude-cli:// 链接"} · 全机仅一个默认入口</p>
      {disconnected ? <p>无法连接本机服务，请刷新状态后重新预览。</p> : row.default && !row.restore && <p>暂不能恢复系统链接，请核对原处理器记录和应用归属。{row.resume && row.saved && "可在「维护与文件位置」查看路径和归属。"}</p>}
      {!row.default && !canChange && <p>请先核对系统链接归属、完成部署并检查入口后再接管。</p>}
      <div className={css.line}>
      {canChange && (!change ? <button className={css.link} disabled={busy} onClick={()=>act("link-preview")}><Globe2/>
        {row.default ? "恢复上一个处理器" : "设为默认入口"}</button> :
        <div className={css.maintenance} data-required="true"><strong>{change.before} → {change.after}</strong>
          <p>{row.default ? change.after==="取消登记" ? "将取消本工具的链接应用登记。之后的默认处理器由 macOS 决定。" :
            "将恢复之前的 claude-cli:// 链接设置。" : "所有 claude-cli:// 链接将交给新入口并通过终端打开。"}普通网页不受影响。请按 macOS 提示确认。</p>
          <div className={css.buttons}><GlassButton tint={.82} className="quiet" disabled={busy} onClick={()=>setChange(undefined)}>取消</GlassButton>
            <GlassButton material="tinted" className={css.primary} disabled={busy} onClick={()=>act("link")}>确认切换</GlassButton></div></div>)}
      {row.saved && <NetworkHelp/>}
      </div>
    </section>}
  </>;
}

function Wizard({host, names, started, initial, back, reload, onBusy}:{onBusy:(busy:boolean)=>void; host?:Host; names:string[]; started:(installing?:boolean)=>void; initial:string; back:(name:string)=>void; reload:()=>void}) {
  const [name,setName] = useState(host?.name ?? initial);
  const [access,setAccess] = useState<Access>();
  const [listener,setListener] = useState("");
  const [existing,setExisting] = useState(false);
  const [reuse,setReuse] = useState(!!(host?.saved || (host?.recover && !host.last?.quit_required)));
  const [node, setNode] = useState("");
  const [resuming, setResuming] = useState(!!host);
  const [server, setServer] = useState("");
  const [options, setOptions] = useState<Options>();
  const [plan, setPlan] = useState<Preview>();
  const confirmation = useRef<HTMLElement>(null);
  useEffect(()=>{ if (plan) confirmation.current?.focus(); },[plan]);
  const [maintenance, setMaintenance] = useState<Status>();
  const [first,setFirst] = useState<string|null>(null);
  const selected = first ?? node;
  const probe = useExitProbe(reuse || existing || !server ? "" : selected, true);
  function edited() {
    setError("");
    probe.refresh();
  }
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [applying,setApplying] = useState(false);
  useNavigationLock(applying);
  useLayoutEffect(()=>{
    onBusy(applying);
    return ()=>onBusy(false);
  },[applying,onBusy]);
  const [controller] = useState(()=>new AbortController());
  const {signal} = controller;
  async function load(mode?:boolean, recover=reuse) {
    setBusy(true); setError(""); setPlan(undefined); setNode(""); setOptions(undefined);
    probe.refresh();
    try {
      const info = await api<Access>("local/access",{},signal);
      setAccess(info);
      const useExisting = !resuming && (mode ?? preferExisting(info));
      if (useExisting !== existing) {setFirst(null);setServer("");}
      setExisting(useExisting);
      setListener(info.listeners.length===1 ? info.listeners[0].value : "");
      const data:Options = info.dependencies || recover || useExisting ? {dependencies:info.dependencies,saved:recover} :
        await api<Options>("local/options",{automatic:true},signal);
      setOptions(data);
      const nodes = data.subscriptions?.[0]?.nodes;
      setNode(nodes?.length === 1 ? nodes[0] : "");
      if (data.dependencies) {
        const next = await api<Preview>("local/preview",{dependencies:true},signal);
        if (hostAction(next) !== "install") throw new Error("请重新检测应用。");
        setPlan(next);
      }
    } catch(e) {setError((e as Error).message);}
    finally {setBusy(false);}
  }
  useEffect(()=>{load(); return ()=>controller.abort();},[controller]);
  useEffect(()=>{
    if (!plan?.ticket) return;
    const timer = setTimeout(()=>{
      setPlan(undefined);
      setError("预检已过期，请重新发起部署。");
    }, 15 * 60 * 1000);
    return ()=>{
      clearTimeout(timer);
      api("local/cancel", {ticket:plan.ticket}).catch(()=>{});
    };
  }, [plan]);
  const nameError = !simulation && !resuming && access ? hostNameError(name,names) : "";
  async function submit(authorized=false, manualHelp=false) {
    if (busy || signal.aborted || (plan && !authorized)) return;
    if (!plan && nameError) {setError(nameError);return;}
    if (!plan && !probe.form.current?.reportValidity()) return;
    if ((!plan || plan.action==="reload") && !reuse && !existing && !probe.ready) {
      setError("");
      probe.retry();
      return;
    }
    setBusy(true); setError("");
    try {
      const next = plan?.ticket ? plan : existing
        ? await api<Preview>("local/connect",{name,listener,confirmed:true},signal)
        : reuse
        ? await api<Preview>("local/preview",{name,resume:true},signal)
        : await probe.prepare<Preview>(signal, resuming, manualHelp);
      if (signal.aborted) return;
      if (!next) { setPlan(undefined); return; }
      const action = hostAction(next);
      if (manualHelp || action === "reload" || (!plan?.ticket && (existing || action !== "deploy"))) {
        setPlan(next);
        return;
      }
      setApplying(true);
      await api("local/run",{ticket:next.ticket,maintenance:action==="maintenance",
        confirm_exit:existing ? next.egress_ip : undefined,
        package:action==="install" ? next.package : undefined},signal);
      if (action === "deploy" && next.egress_ip) rememberExit("host/"+name, next, "部署前实测");
      if ((action === "maintenance" || action === "reserve") && !host?.saved) {
        // Keep the masked form mounted across a Verge reload. Never persist a node in browser storage.
        setMaintenance({state:"running"});
        let status:Status;
        do {
          try {status = await api<Status>("local/status",{},signal);}
          catch {if (!signal.aborted) started(); return;}
          if (signal.aborted) return;
          setMaintenance(status);
          if (status.state === "running") await new Promise(resolve=>setTimeout(resolve,900));
        } while (!signal.aborted && status.state === "running");
        if (status.name===name && status.state==="action_required" && status.quit_required) {
          setResuming(true);
          setMaintenance(undefined);
          setPlan(undefined);
          setError("配置尚未写入。请完全退出 Clash Verge，再重新预览并确认维护。");
          probe.refresh();
          return;
        }
        if (status.name===name && status.state==="action_required" && status.reload_required) {
          setResuming(true);
          setPlan({...next,action:"reload",maintenance:false,ticket:undefined,message:status.message});
          return;
        }
      }
      if (!signal.aborted) started(action==="install");
    } catch(e) {
      if (signal.aborted) return;
      setError((e as Error).message);
      if (plan?.action !== "reload") setPlan(undefined);
    } finally {setApplying(false);setBusy(false);}
  }
  const source = options?.subscriptions?.[0];
  const ready = reuse ? !!options : existing ? !!listener : first !== null || !!source;
  return <div className={css.layout+" "+css.setup}>
    <div className={css.editor} data-confirming={!!plan}>
    <header>
      <h1>{host ? "继续部署主机环境" : names.length>0 && !simulation ? "另名新建主机环境" : "部署 Claude Code 环境"}</h1>
      <p className={css.setupIntro}>{simulation ? "使用示例专用代理，或切换到新建双跳，体验主机首次部署。" :
        !host && names.length>0 ? "新建独立受管环境，保留已有主机环境、账号和专用浏览器不变。" :
        "直接在这台 Mac 上运行，使用独立账号目录和专用 Chrome。"}
        {!simulation && !host && !names.length && !resuming && !plan && <PracticeLink host/>}
      </p>
    </header>
    <form id="host-form" ref={probe.form} data-resume={resuming} onChange={edited} method="post" autoComplete="off" spellCheck={false} onSubmit={e=>e.preventDefault()}>
      <fieldset disabled={busy}>
        {access && !plan && !resuming && <section className={css.card}>
          <GlassTabs className="segmented" aria-label="接入方式" value={existing?"existing":"new"}
            options={[{value:"existing",label:"接入已有专用代理"},{value:"new",label:"新建双跳"}]}
            onValueChange={v=>{if (!busy) void load(v==="existing");}}/>
          {access.notice && <p>{access.notice}。已有代理只读接入，新建双跳可能需要手动配置。</p>}
          {access.ruleOrder && <p role="status">防直连规则已齐，但顺序未通过检查。请将已有拒绝规则移到 MATCH 等普通分流规则之前并重载，无需重复添加。</p>}
          <div className={css.field}><label htmlFor="host-name">环境名称</label>
            <GlassInput optics={fieldOptics} size="lg" id="host-name" clearLabel="清空名称" className={css.input} value={name} readOnly={!!simulation}
              onValueChange={value=>{setName(value);edited();}} required maxLength={32} aria-invalid={!!nameError} aria-describedby={nameError ? "host-name-error" : undefined} pattern="[a-z][a-z0-9]*(?:-[a-z0-9]+)*"/>
            {nameError && <small id="host-name-error" className={css.error}>{nameError}</small>}
          </div>
        </section>}
        {resuming && !plan && <p className={css.gate}>继续部署「{name}」。请沿用原连接参数，如需更换节点，请返回并另名新建。</p>}
        {existing && access && !plan && <section className={css.card}>
          {access.listeners.length ? <Picker name="listener" label="专用代理组与本机端口" value={listener}
            placeholder="请选择专用代理" options={access.listeners} onSelect={value=>{setListener(value);edited();}}/> :
            <p role="status">未找到可用的专用监听。请在原配置中增补并重载，再重新读取。</p>}
          {simulation ? <p>已选中示例专用代理。模拟检测出口后，即可确认接入。</p> : <>
          <p>只用当前生效的 Clash Verge 监听，不改配置。专用组只选一个具体落地节点，中转可以切换。</p>
          <button type="button" className={css.link} onClick={()=>load(true)}><RefreshCw/>重新读取本机配置</button>
          <details open={!access.listeners.length || !!access.rules.length}>
            <summary>如何补齐专用监听和防直连规则</summary>
            <p>在原来源分别增补，保留其他条目。将示例节点名替换成已有落地，名称与端口须未占用。不要覆盖整张列表。</p>
            <Command value={'proxy-groups:\n  - {name: Claude-Exit, type: select, proxies: ["已有落地节点名"]}\nlisteners:\n  - {name: Claude-In, type: mixed, listen: 127.0.0.1, port: 42123, proxy: Claude-Exit}'}/>
            {access.rules.length ? <><p>把以下缺失规则放在普通分流之前，已有拒绝规则也要检查顺序。</p>
              <Command value={access.rules.map(r=>"- "+r).join("\n")}/></> : !access.ruleOrder && <RuleList/>}
          </details></>}
        </section>}
        {reuse && host?.recover && !plan && <section className={css.card}>
          <h2>找回原连接</h2><p>重载原配置后，用保留的端口 {host.port}、代理组和原出口核验。不会改写 Clash。</p>
          {!host.external && <button type="button" className={css.link} onClick={()=>{setReuse(false);void load(false,false);}}>改用原参数继续双跳部署</button>}
        </section>}
        {access && !reuse && !existing && <div hidden={!!plan}>
          <input type="hidden" name="env" value={name} />
          <FirstHop first={first} setFirst={setFirst} invalidate={edited}>
            {source ? <NodePicker source={source} node={node} onSelect={value=>{edited();setNode(value);}}/> :
              <p role="status">{busy ? "正在检测…" : "没有可选节点时，可以切换到首跳 VPS。"}</p>}
            <div className={css.sources}>
              {!simulation && !source && !busy && <NetworkHelp/>}
              <button type="button" className={css.link} aria-busy={busy && !options} onClick={()=>load(false)}><RefreshCw />{busy && !options ? "正在检测…" : simulation ? "刷新示例节点" : source ? "刷新订阅" : "重新检测"}</button>
            </div>
          </FirstHop>
          {simulation ? <ExampleLanding server={server} first={first} setServer={setServer} setFirst={setFirst} invalidate={edited}/>
            : <Landing onServer={setServer} invalidate={edited}/>}
        </div>}
        {maintenance && plan && busy && maintenance.state==="running" && <TaskProgress {...maintenance}/>}
        <section className={css.card} ref={confirmation} tabIndex={plan ? -1 : undefined}
          aria-label={plan ? "确认主机部署操作" : undefined} hidden={(!host?.saved && !plan && !error) || (!!maintenance && busy && plan?.maintenance)}>
        {host?.saved && !plan && <p>保留原账号、浏览器目录和已保存的网络设置。</p>}
        {plan && <h2>{plan.action==="reload" ? "等待重新加载" : plan.package ? "准备应用" : existing ? "确认专用出口" : plan.manual ? "手动接入 Clash Verge" : plan.maintenance ? "更新当前配置的扩展" : plan.action==="publish" ? "已找到专用连接，请验证并部署" : "等待重新加载"}</h2>}
        {plan && <>
          {existing && !plan.package && <p>{name} 将引用 {access?.listeners.find(l=>l.value===listener)?.label}。请确认 {plan.egress_ip} 是预期的固定出口。{simulation ? "接入前会模拟复核。" : "发布前会再次联网核验。"}</p>}
          {plan.package && (simulation ? <p>模拟准备 {plan.package}，完成后自动回到部署向导。不会下载或安装应用。</p> : <><p>需要 {plan.package}。确认后才会下载这一项。{host?.saved && hostDeploymentComplete(host) ? "安装完成后请刷新主机状态，按提示离线修复入口。" : "安装完成后再继续。"}</p>
            <p>{plan.missing[0].source} → {plan.missing[0].destination}</p></>)}
          {plan.manual && <div className={css.maintenance} data-required="true">
            <p>{plan.manual}。本工具不会改写 Clash 配置。</p>
            {plan.action==="reserve" ? <p>先为此环境预留本机端口 {plan.port}，确认后再手动配置。不会接管已有监听。</p> : <>
              {plan.needs?.length ? <p role="status">仍需添加或核对 · {plan.needs.join("、")}</p> : null}
              {plan.differences?.map(line=><p key={line}>{line}</p>)}
              <p>打开 Clash Verge → 订阅，右键当前订阅，在节点、代理组和规则扩展中分别增补。保留原条目，核对自定义脚本处理后的结果。</p>
              <p>节点的 server 填连接地址。页面测得的公网出口只用于验证。本人可在本机重新检测并查看固定入口 IPv4 和必填参数，请勿分享。</p>
              {plan.guidance ? plan.guidance.map(line=><p key={line}>{line}</p>) :
                <GlassButton type="button" disabled={!!probe.checking} onClick={()=>submit(true,true)}>重新检测并查看接入参数</GlassButton>}
              <p>1. 复制订阅首跳，或按原输入创建首跳 VPS。保留原协议、端口、认证和传输参数。字段须完全一致，未设置的字段请勿另加。</p>
              <Command value={plan.first!}/>
              <p>2. 按原参数创建落地节点，dialer-proxy 填上面的首跳名，ip-version 填 ipv4。落地名称为</p>
              <Command value={plan.group+"-exit"}/>
              <p>3. 创建 select 组，仅加入上述落地节点，组内只留 name、type 和 proxies 三项。可复制以下条目。</p>
              <Command value={'- {name: '+plan.group+', type: select, proxies: ['+plan.group+'-exit]}'}/>
              <p>4. 在当前订阅扩展配置（Merge）的 listeners 添加 type 为 mixed 的监听。若已有共享或继承的监听，请在原来源增补，避免整表覆盖。listen 填 127.0.0.1，port 填 {plan.port}，proxy 填上述组名。可复制以下条目。</p>
              <Command value={'- {name: '+plan.group+'-in, type: mixed, listen: 127.0.0.1, port: '+plan.port+', proxy: '+plan.group+'}'}/>
              <p>5. 将防直连规则放在普通分流前，重载当前订阅再检测。若原脚本移除了配置，请先在原处修正。</p>
              <RuleList />
            </>}
          </div>}
          {plan.maintenance && (simulation ? <p>模拟备份配置并添加双跳连接，随后可体验重载和复检。</p> : <div className={css.maintenance} data-required="true">
            <p>将备份当前订阅的扩展，增补双跳节点、专用组、监听和防直连规则。订阅的节点和规则仍可更新。重载可能短暂中断网络。</p>
            {plan.cloned && <p>会为当前订阅单独复制共享扩展。</p>}
            {plan.new_listener_list && <p>将新建本订阅的监听列表，今后上游新增监听需手动合并。</p>}
            <p>{plan.relaunch ? "请先完全退出 Clash Verge，写入后再重新打开。" : "写入后，请在 Clash Verge 重新加载当前配置。"}</p>
          </div>)}
          {plan.action === "reload" && (!plan.manual || maintenance) && <p role="status">{maintenance?.message || plan.message || "连接已写入，请在 Clash Verge 重新加载当前配置，再检查一次。"}</p>}
        </>}
        {error && <p role="alert" className={css.error}>{error}</p>}
        {!error && plan?.action==="reload" && probe.failure && <p role="alert" className={css.error}>{probe.failure}</p>}
        <div className={css.buttons}>
          {!simulation && plan?.package && <GlassButton tint={.82} type="button" className="quiet" onClick={()=>{if (host) back(name); else {reload();void load();}}}>已安装，重新检测</GlassButton>}
          {plan && !plan.package && !(simulation && resuming) && <GlassButton tint={.82} type="button" className="quiet" onClick={()=>{setMaintenance(undefined);setPlan(undefined);
            requestAnimationFrame(()=>document.getElementById("host-deploy")?.focus());
          }}>返回修改</GlassButton>}
          {plan ? <GlassButton material="tinted" type="button" className={css.primary} disabled={!!probe.checking} onClick={()=>submit(true)}>
            {busy || probe.checking ? <><LoaderCircle className={css.spinner}/>正在处理…</> :
              plan.action==="reload" && !reuse && !existing && !probe.ready ? "重新检测出口" : simulation ?
              plan.package ? "模拟准备依赖" : existing ? "确认出口并模拟接入" : plan.maintenance ? "模拟添加连接" : "模拟重载并部署" :
              plan.package ? "下载并安装或打开安装窗口" : existing ? "确认出口并接入" : plan.action === "reserve" ? "预留端口并查看配置步骤" : plan.maintenance ? "备份并添加连接" :
              plan.action === "reload" ? "重新检测并部署" : "验证并部署"}</GlassButton> :
            (!access || reuse && !ready) && <GlassButton material="tinted" type="button" className={css.primary} onClick={()=>load()}>{busy ? "正在检查…" : "重新检测"}</GlassButton>}
        </div>
        </section>
      </fieldset>
    </form>
      {!simulation && !host && resuming && !busy && <button type="button" className={css.link} onClick={()=>back(name)}>返回查看部署记录</button>}
      {!simulation && (plan?.maintenance || (!access && !plan && !busy && !reuse)) && <NetworkHelp />}
    </div>
    <RouteSummary probe={probe} prompt={existing || reuse || !access || plan ? undefined : routePrompt(selected,server)} saved={reuse} result={plan} disabled={busy}
      hint={simulation ? "仅展示示例出口，不发起网络请求" : reuse ? "继续时联网复核原出口" : existing ? "点击后通过专用监听访问 ipify，服务方可见连接来源" : "点击联网检测，通过 IPinfo 查询出口和时区"}/>
    {!plan && access && <DeployAction host disabled={busy || !!nameError || !ready || !!probe.checking || (!existing && !reuse && !(selected && server))}
      hint={nameError ? "请先修改环境名称。" : !ready ? "请先完成上方的接入配置。" :
        reuse ? "将重新核对原有连接和出口。" : existing ? "先检测所选代理的实际出口，再确认接入。" :
        !selected ? "请选择首跳节点，或填写首跳 VPS。" : !server ? "请填写出口 VPS。" :
        !probe.ready ? "先核对公网出口，检测通过后再部署。" : "如需维护共享配置，会先请你确认。"}
      submitting={!!probe.checking || (busy && !!options)} onDeploy={()=>submit()}
      text={probe.checking || busy && options ? "正在核对…" : simulation ? existing || !probe.ready ? "模拟检测出口" : "模拟部署主机环境" : reuse ? "联网核验并继续部署" :
        existing || !probe.ready ? "联网检测出口" : host ? "继续部署" : "一键部署主机环境"}/>}
  </div>;
}

export default function Local() {
  const [revision, refresh] = useState(0);
  const {hosts, status, error, setStatus, refreshing, readAt} = useHosts(revision);
  const location=useLocation();
  const [selected, select] = useState<string>(() => {
    if (simulation) return "";
    if (location.state?.host) return location.state.host;
    try {return sessionStorage.getItem("asvm_current_host") || "";} catch {return "";}
  });
  const [editing, edit] = useState(false);
  const [adding, add] = useState(false);
  const [locked,lock] = useState(false);
  const reload = ()=>refresh(n=>n+1);
  const running = status?.state === "running";
  const {ordered, current, creating, configuring} = resolveHostView(hosts, {
    selected, statusName: status?.name, running, editing, adding, needsDeployment: hostNeedsDeployment,
  });
  const [dismissed,dismiss]=useState<Status>();
  const missing=!!readAt && !!selected && !current;
  useEffect(()=>{
    if (simulation || !readAt) return;
    if (missing) edit(false);
    try {
      if (selected && current) sessionStorage.setItem("asvm_current_host",selected);
      else sessionStorage.removeItem("asvm_current_host");
    } catch { /* Storage can be unavailable in a private window. */ }
  },[selected,missing,current,readAt]);
  const fresh = simulation ? demoEnv : Array.from({length:ordered.length+1},(_,i)=>i ? "work-"+(i+1) : "work").find(n=>!ordered.some(h=>h.name===n))!;
  const showing = !running && !configuring && !!current && !!readAt;
  if (simulation && status?.state==="complete") return <main className={"wrap "+css.focusPage+" "+css.demoComplete}>
    <section className={css.card+" "+css.progressPanel}><TaskProgress {...status}/></section>
  </main>;
  return <main className={(configuring || running ? "wrap " : "wrap vm-home ")+css.focusPage}>
    {!configuring && <div className="page-head">
      {running ? <div>
        <h1>{error ? "部署进度中断" : simulation ? "正在模拟部署" : "正在部署主机环境"}{status.name && <small>{status.name}</small>}</h1>
        {!error && <p className="health">{simulation ? "刷新或关闭标签页会清空本次演练。" : "部署在后台运行，关闭页面后可回来查看。"}</p>}
      </div> : <div className="vm-title">
        <h1>{current ? (current.kind==="ny" ? "原装 NY" : current.name) : "主机环境"}</h1>
        {current && showing && <span className={"state"+(current.ready ? " good" : "")}>{state(current)}</span>}
        {current?.kind==="ny" && <span className={"state "+css.readonlyTag}>只读查看</span>}
      </div>}
      <div className="page-actions">
        {!running && readAt && !!ordered.length && <GlassButton tint={.82} className="quiet" disabled={locked} onClick={()=>add(true)}>
          <Plus aria-hidden="true"/>另名新建</GlassButton>}
        <GlassButton tint={.82} className="quiet" disabled={locked || refreshing} aria-busy={refreshing}
          onClick={reload}><RefreshCw aria-hidden="true"/>{refreshing ? "正在刷新…" : "刷新状态"}</GlassButton>
      </div>
    </div>}
    {configuring && (editing || adding) && !!ordered.length && !running && <div className={css.wizardNav}>
      <button type="button" className={css.link} disabled={locked} onClick={()=>{edit(false);add(false);}}>
        <ArrowLeft aria-hidden="true"/>返回 {current ? (current.kind==="ny" ? "原装 NY" : current.name) : "主机环境"}
      </button>
    </div>}
    {error && <p className="incident" role="alert">{error}</p>}
    {running && <section className={css.card+" "+css.progressPanel}>
      <TaskProgress {...status} stale={!!error}/>
    </section>}
    {!running && !configuring && !readAt && !error && <p role="status">正在检查本机环境…</p>}
    {missing && !configuring && <p role="alert" className="incident">未找到原主机环境「{selected}」。请重新选择。
      <button type="button" className={css.link} onClick={()=>{edit(false);select("");}}>返回环境列表</button></p>}
    {!running && status && status.state !== "idle" && (status.record_error || (dismissed!==status && (!configuring || !ordered.length || !status.name && ["failed","action_required"].includes(status.state)) &&
      (status.early ? !current || status.name===current.name || !hosts?.some(h=>h.name===status.name) :
        !status.name || !hosts?.some(h=>h.name===status.name)))) &&
      <section className={css.card+" "+css.progressPanel}>
        {status.name && <strong>上次部署 · {status.name}</strong>}<TaskProgress {...status}/>
        {!status.record_error && status.state==="failed" &&
          <button type="button" className={css.link} onClick={()=>dismiss(status)}>关闭本次失败提示</button>}
      </section>}
    {!running && !configuring && (ordered.length>1 || missing && ordered.length>0) && <HostCards disabled={locked || !readAt} hosts={ordered} current={current}
      onSelect={name=>{edit(false);select(name);}}/>}
    {configuring ? <Wizard onBusy={lock} key={creating ? "new" : current?.name} host={creating ? undefined : current} names={ordered.map(h=>h.name)} initial={fresh} reload={reload}
      back={name=>{select(name);add(false);edit(false);reload();}}
      started={installing=>{
        setStatus({state:"running"});
        if (!installing) {edit(false);add(false);select("");}
        reload();
      }}/> : showing && current && <Detail key={current.kind+":"+current.name} onBusy={lock} readAt={readAt} host={current} refresh={reload} resume={()=>{select(current.name);edit(true);}} />}
  </main>;
}
