import {Link} from "react-router";
import {GlassButton} from "./liquid-glass/glass-button";
import { DeployAction, FirstHop, Landing, NodePicker, TaskProgress, RouteSummary, type Subscription } from "./Deployment";
import { useExitProbe, type Exit } from "./useExitProbe";
import { hostAction } from "./request";
import { HostChecks, Command, Help, StartClaude } from "./Care";
import Maintenance from "./Maintenance";
import { useEffect, useRef, useState } from "react";
import { ExitSummary, State } from "./components.jsx";
import { canChangeHostHandler, previousExit, rememberExit } from "./panel.js";
import { ChevronRight, LoaderCircle, RefreshCw, ShieldCheck } from "lucide-react";
import { api, type DeploymentState, type Progress } from "./api";
import css from "./Console.module.css";

interface Status { reload_required?:boolean; state: DeploymentState; name?: string; step?: string; steps?:Progress["steps"]; message?: string; record_error?: boolean }
interface Host {
  kind: "ny" | "managed";
  name: string;
  ready: boolean;
  resume: boolean;
  saved: boolean;
  retired?: boolean;
  launcher?: string;
  default: boolean | null;
  restore?: boolean;
  online: boolean | null;
  ipv6Probe?: string;
  exit?:Partial<Exit>;
  location_mismatch?:boolean;
  checks: Record<string, boolean | null>;
  last?: Status;
}
interface Preview extends Partial<Exit> {
  message?:string;
  action: "install" | "reload" | "listener" | "publish";
  ticket?: string;
  maintenance: boolean;
  relaunch: boolean;
  cloned?: boolean;
  inherited?: boolean;
  package?: string;
  port?: number;
  tun?: boolean;
  ipv6?: boolean;
  missing: {name:string; source:string; destination:string}[];
}
interface Options { subscriptions?:Subscription[]; groups?: {label:string; value:string}[]; dependencies?: boolean }
interface Switch {ticket:string; before:string; after:string}
const labels: Record<string, string> = {
  account:"专用账号目录", app:"浏览器入口", webrtc:"浏览器防护", listener:"专用连接",
  reject:"全局拒绝规则", tun:"TUN 已开启", ipv6:"代理配置禁用 IPv6", dns_ipv6:"代理 DNS 禁用 IPv6",
};
const title = (h: Host) => h.kind === "ny" ? "NY" : h.name;
const failedChecks = (h:Host) => Object.values(h.checks).includes(false);
const incompleteChecks = (h:Host) => Object.keys(labels).some(k => (k !== "app" || h.kind === "managed") && h.checks[k] !== true);
const state = (h: Host) => h.last?.record_error ? "部署记录异常" : h.retired ? "入口已卸载" : !h.ready ? h.resume && !h.saved ? "待继续" : "入口不完整" :
  h.checks.listener === false || h.checks.reject === false ? "请检查网络" :
  failedChecks(h) ? "请检查防护" :
  incompleteChecks(h) ? "部分检查无法确认" : h.kind === "ny" ? "已识别 · 只读" : "入口就绪";

function useHosts(revision:number) {
  const [hosts, setHosts] = useState<Host[]>();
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
          setHosts(result.hosts);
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
  return {hosts, status, error, setStatus, refreshing};
}

function NetworkHelp() {
  return <Help title="Clash 如何分流？">
    <p>专用入口经所选首跳连接 VPS。当前配置的扩展会在普通分流前拦截 Anthropic 相关域名和地址，避免从其他入口直连。不会自动切换 TUN 或 IPv6。</p>
    <RuleList />
  </Help>;
}

function RuleList() {
  const [rules, setRules] = useState("");
  return rules ? <pre className={css.policy}>{rules}</pre> :
    <button type="button" className={css.link} onClick={()=>api<{rules:string[]}>("local/policy")
      .then(data=>setRules(data.rules.join("\n"))).catch(()=>setRules("无法读取规则清单，请刷新。"))}>查看所需规则</button>;
}

type DetailProps = {host:Host; resume:()=>void; refresh:()=>void};

function Detail({revision,...props}:DetailProps & {revision:number}) {
  // Keep only the open sections across refresh. Discard old reports and confirmation tickets.
  const [open, setOpen] = useState(false);
  return <DetailContent key={revision} {...props} open={open} setOpen={setOpen}/>;
}

function DetailContent({host, resume, refresh, open, setOpen}:DetailProps & {
  open:boolean; setOpen:(value:boolean)=>void;
}) {
  const [active, setActive] = useState<Host>();
  const [change, setChange] = useState<Switch>();
  const [message, setMessage] = useState("");
  const [pending, setAction] = useState("");
  const busy = !!pending;
  const row = active ? {...active, last:host.last} : host;
  const sample = previousExit("host/"+host.name);
  async function act(action:"verify"|"link-preview"|"link") {
    setAction(action); setMessage("");
    try {
      if (action === "verify") {
        setActive(undefined);
        const result = await api<Host>("local/verify",{name:host.name,confirmed:true,location:true});
        if (result.exit) rememberExit("host/"+host.name, result.exit, "上次实测", result.location_mismatch);
        setActive(result);
      }
      if (action === "link-preview") setChange(await api<Switch>("local/link-preview",{name:host.name,restore:row.default}));
      if (action === "link") {
        await api("local/link",{ticket:change?.ticket,confirmed:true});
        setMessage("已核对系统默认处理器。"); setActive(undefined); refresh();
      }
    } catch(e) { setMessage((e as Error).message); setChange(undefined); if(action === "verify") setActive(undefined); }
    finally {setAction(""); if(action === "link") setChange(undefined);}
  }
  if (host.last?.record_error) return <section className={css.card}>
    <h2>{title(host)} · 部署记录异常</h2>
    <p className={css.gate} role="alert">{host.last.message}</p>
  </section>;
  const failed = row.saved && failedChecks(row);
  const canChangeLink = canChangeHostHandler(row);
  const launcher = row.launcher && ('"' + row.launcher.replace(/["$`\\]/g, "\\$&") + '"');
  return <>
    {row.ready && <ExitSummary sample={sample} busy={pending==="verify"}
      disabled={busy} onCheck={()=>act("verify")}
      status={pending==="verify" ? "正在核对专用出口" :
        active?.location_mismatch ? <span className="problem">ipify 匹配，IPinfo 返回了不同的 IP</span> :
        active?.online === false ? <span className="problem">出口未通过{!active.exit && sample && " · 保留上次读数"}</span> :
        active?.online === true ? (active.exit?.timezone ? "本次实测 · IP 匹配" : "IP 匹配 · 未取得出口时区") :
        active ? "连接未就绪，未验证出口" :
        sample?.locationMismatch ? <span className="problem">上次检测 IP 不一致，请重新检测</span> :
        sample?.source || "尚无联网记录"}>
      <span>经专用代理访问 ipify 和 IPinfo</span>
    </ExitSummary>}
    <section className={css.card+" "+css.hostStatus}>
    {(!row.ready || row.retired || failed || incompleteChecks(row) || row.kind==="ny") && <div className={css.heading}><h2><ShieldCheck />{title(row)}</h2>
      <State tone={!row.ready || row.retired ? "attention" : failed ? "problem" : incompleteChecks(row) ? "attention" : "good"}>{state(row)}</State></div>}
    {row.kind === "ny" && <p>原装环境，只读查看。保留原账号、浏览器和命令。</p>}
    {row.last && row.last.state !== "idle" && row.last.state !== "complete" && <TaskProgress {...row.last}/>}
    {row.retired && <p>已保留账号与浏览器数据。选择「维护 → 预览更新与修复」即可恢复入口。</p>}
    {row.checks.cli === false && <p className={css.gate}>受管入口需要官方 Claude Code 2.1.332。缺少程序请继续部署，已有合规程序请在「维护」中更新入口。</p>}
    {!row.ready && !row.retired && <p className={css.gate}>{row.resume ? "继续部署会保留已完成的步骤。" :
      "请检查原配置、入口和权限。不会覆盖现有文件。"}</p>}
    {row.resume && !row.retired && (!row.ready || row.last?.state !== "complete") &&
      <div className={css.buttons}><GlassButton material="tinted" className={css.primary} onClick={resume}>继续部署</GlassButton></div>}
    {row.checks.webrtc === false && <p className={css.gate}>退出该专用 Chrome，再从专属入口打开以应用浏览器防护。</p>}
    {row.checks.listener === false && <p className={css.gate}>请在 Clash Verge 选回部署时的订阅，重新加载后刷新检查。</p>}
    {row.checks.reject === false && <p className={css.gate}>请先补齐拒绝规则并检查顺序，再验证出口。</p>}
    {row.ipv6Probe && <p>专用代理 IPv6 实测 · {row.ipv6Probe}</p>}
    {row.ready && <HostChecks name={row.name}>{stale=>
      row.kind==="managed" && launcher && !failed && !row.retired && row.last?.state!=="failed" &&
        row.last?.state!=="action_required" && row.checks.listener &&
        row.checks.reject && row.checks.webrtc &&
        <StartClaude kind="host" name={row.name} command={launcher} disabled={busy || stale}>
          <p>在启动台搜索「Claude Chrome - {row.name}」，用专用 Chrome 打开授权链接。登录后用 /status 查看账号。</p>
        </StartClaude>}
    </HostChecks>}
    </section>
    <section className={css.readiness} aria-label="连接与维护">
    <details open={open || !row.ready || row.retired || !!change} onToggle={e=>setOpen(e.currentTarget.open)}>
      <summary>{row.ready ? "更多" : "连接与维护"}</summary>
      {row.kind==="ny" && launcher && <Command value={launcher}/>}
      {(row.ready || canChangeLink) && <>
        <p>{row.default === null ? "无法确认归属" : row.default ? "当前接收 claude-cli:// 链接" : "当前未接管链接"} · 全机仅一个默认入口</p>
        {canChangeLink &&
          (!change ? <button className={css.link} disabled={busy} onClick={()=>act("link-preview")}>
            {row.default ? "恢复上一个处理器" : "设为默认入口"}</button> :
            <div className={css.maintenance} data-required="true"><strong>{change.before} → {change.after}</strong>
              <p>{row.default ? "将恢复之前的 claude-cli:// 链接设置。" : "所有 claude-cli:// 链接将交给新入口并通过终端打开。"}普通网页不受影响。请按 macOS 提示确认。</p>
              <div className={css.buttons}><GlassButton tint={.82} className="quiet" disabled={busy} onClick={()=>setChange(undefined)}>取消</GlassButton>
                <GlassButton material="tinted" className={css.primary} disabled={busy} onClick={()=>act("link")}>确认切换</GlassButton></div></div>)}
      </>}
      {row.saved && !row.ready &&
        <ul className={css.checks}>{Object.entries(labels).filter(([key])=>
          key!=="app" || row.kind==="managed").map(([key,label])=>
          <li key={key}>{label}<span data-state={row.checks[key] == null ? "idle" : row.checks[key] ? "complete" : "action_required"}>
            {row.checks[key] === undefined ? "未检查" : row.checks[key] === null ? "无法确认" : row.checks[key] ? "通过" : "请核对"}</span></li>)}</ul>}
      {row.saved && <NetworkHelp />}
      {row.kind === "managed" && row.resume && row.saved && <Maintenance kind="host" name={row.name} refresh={refresh} />}
      {row.ready && <Link className={css.link} to={"/accept/host/"+row.name}>出口与浏览器检测<ChevronRight/></Link>}
    </details>
    {message && <p role="status">{message}</p>}
    </section>
  </>;
}

function Wizard({host, started}:{host?:Host; started:()=>void}) {
  const name = host?.name ?? "work";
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
  const probe = useExitProbe(host?.saved || !server ? "" : selected, true);
  function edited() {
    setError("");
    probe.refresh();
  }
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [controller] = useState(()=>new AbortController());
  const {signal} = controller;
  async function load() {
    setBusy(true); setError(""); setPlan(undefined); setNode(""); setOptions(undefined);
    try {
      const data = await api<Options>("local/options", host?.saved ? {resume:host.name} : {automatic:true},signal);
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
  async function submit(authorized=false) {
    if (busy || signal.aborted || (plan && !authorized) || (!plan && !host?.saved && !probe.ready)) return;
    setBusy(true); setError("");
    try {
      const next = plan?.ticket ? plan : host?.saved
        ? await api<Preview>("local/preview",{name,resume:true},signal)
        : await probe.prepare<Preview>(signal, resuming);
      if (signal.aborted) return;
      if (!next) { setPlan(undefined); return; }
      const action = hostAction(next);
      if (action === "reload" || (!plan?.ticket && action !== "deploy")) {
        setPlan(next);
        return;
      }
      await api("local/run",{ticket:next.ticket,maintenance:action==="maintenance",
        package:action==="install" ? next.package : undefined},signal);
      if (action === "deploy" && next.egress_ip) rememberExit("host/"+name, next, "部署前实测");
      if (action === "maintenance" && !host?.saved) {
        // Keep the masked form mounted across a Verge reload. Never persist a node in browser storage.
        setMaintenance({state:"running",step:"正在核对网络配置"});
        let status:Status;
        do {
          status = await api<Status>("local/status",{},signal);
          if (signal.aborted) return;
          setMaintenance(status);
          if (status.state === "running") await new Promise(resolve=>setTimeout(resolve,900));
        } while (!signal.aborted && status.state === "running");
        if (status.name===name && status.state==="action_required" && status.reload_required) {
          setResuming(true);
          setPlan({...next,action:"reload",maintenance:false,ticket:undefined,message:status.message});
          return;
        }
      }
      if (!signal.aborted) started();
    } catch(e) {setError((e as Error).message); setPlan(undefined);}
    finally {setBusy(false);}
  }
  const source = options?.subscriptions?.[0];
  const ready = host?.saved ? !!options?.groups : first !== null || !!source;
  return <div className={css.layout+" "+css.setup}>
    <div className={css.editor}>
    <header>
      <h1>{host ? "继续部署主机环境" : "部署 Claude Code 环境"}</h1>
      <p>直接在这台 Mac 上运行，使用独立账号目录和专用 Chrome。</p>
    </header>
    <form id="host-form" ref={probe.form} onChange={edited} method="post" autoComplete="off" spellCheck={false} onSubmit={e=>e.preventDefault()}>
      <fieldset disabled={busy}>
        {!host?.saved && <div hidden={!!plan}>
          <input type="hidden" name="env" value={name} />
          <FirstHop first={first} setFirst={setFirst} invalidate={edited}>
            {source ? <NodePicker source={source} node={node} onSelect={value=>{edited();setNode(value);}}/> :
              !error && <p role="status">{busy ? "正在检测…" : "未找到可用的订阅节点，可切换到首跳 VPS。"}</p>}
            <div className={css.sources}>
              <button type="button" className={css.link} aria-busy={busy && !options} onClick={load}><RefreshCw />{busy && !options ? "正在检测…" : source ? "刷新订阅" : "重新检测"}</button>
            </div>
          </FirstHop>
          <Landing onServer={setServer} invalidate={edited}/>
        </div>}
        {maintenance && plan && (busy || plan.action==="reload") && <TaskProgress {...maintenance}/>}
        <section className={css.card} ref={confirmation} tabIndex={plan ? -1 : undefined}
          aria-label={plan ? "确认主机部署操作" : undefined} hidden={(!host?.saved && !plan && !error) || (!!maintenance && busy && plan?.maintenance)}>
        {host?.saved && !plan && <p>保留原账号、浏览器目录和已保存的网络设置。</p>}
        {plan && !(maintenance && plan.action==="reload") && <h2>{plan.package ? "准备应用" : plan.maintenance ? "更新当前配置的扩展" : "等待重新加载"}</h2>}
        {plan && <>
          {plan.package && <><p>需要 {plan.package}。先确认这一项，安装完成后再继续。</p>
            <p>{plan.missing[0].source} → {plan.missing[0].destination}</p></>}
          {plan.maintenance && <div className={css.maintenance} data-required="true">
            <p>将备份当前配置的扩展，保存双跳节点和专用监听，添加 Anthropic 防直连规则。其他入口的相关访问会被拦截，重载可能短暂中断网络。</p>
            {plan.cloned && <p>会为当前订阅单独复制共享扩展。</p>}
            {plan.inherited && <p>保留继承的连接列表，上游更新后请重新核对。</p>}
            <p>{plan.relaunch ? "请先完全退出 Clash Verge，写入后再重新打开。" : "写入后，请在 Clash Verge 重新加载当前配置。"}</p>
          </div>}
          {plan.action === "reload" && !maintenance && <p>{plan.message || "连接已写入，请在 Clash Verge 重新加载当前配置，再检查一次。"}</p>}
        </>}
        {error && <p role="alert" className={css.error}>{error}</p>}
        <div className={css.buttons}>
          {plan && !plan.package && <GlassButton tint={.82} type="button" className="quiet" onClick={()=>{setMaintenance(undefined);setPlan(undefined);}}>返回修改</GlassButton>}
          {plan ? <GlassButton material="tinted" type="button" className={css.primary} onClick={()=>submit(true)}>
            {busy ? <><LoaderCircle className={css.spinner}/>正在处理…</> : plan.package ? "下载并安装或打开安装窗口" : plan.maintenance ? "备份并添加连接" :
              plan.action === "reload" ? "重新检测并部署" : "验证并部署"}</GlassButton> :
            host?.saved && !ready && <GlassButton material="tinted" type="button" className={css.primary} onClick={load}>{busy ? "正在检查…" : "重新检测"}</GlassButton>}
        </div>
        </section>
      </fieldset>
    </form>
    {(plan?.maintenance || (!plan && !source && first===null && !busy)) && <NetworkHelp />}
    </div>
    <RouteSummary probe={probe} saved={host?.saved} result={plan} disabled={busy}/>
    {!plan && (ready || !host?.saved) && <DeployAction host probe={host?.saved ? undefined : probe} disabled={busy}
      submitting={busy && !!options} onDeploy={()=>submit()}
      text={busy && options ? "正在复核出口…" : host ? "继续部署" : "一键部署主机环境"}/>}
  </div>;
}

export default function Local() {
  const [revision, refresh] = useState(0);
  const {hosts, status, error, setStatus, refreshing} = useHosts(revision);
  const [selected, select] = useState("");
  const [editing, edit] = useState(false);
  const [showOriginal, setShowOriginal] = useState(false);
  const reload = ()=>refresh(n=>n+1);
  const running = status?.state === "running";
  const managed = hosts?.filter(h=>h.kind==="managed") ?? [];
  const original = hosts?.find(h=>h.kind==="ny");
  const current = managed.find(h=>h.name===(selected || status?.name)) ?? (managed.length===1 ? managed[0] : undefined);
  const creating = hosts && !managed.length;
  const configuring = !running && (creating || (editing && current));
  return <main className={"wrap "+css.focusPage}>
    {!configuring && <div className="page-head">
      <div><h1>{running ? <>正在部署主机环境{status.name && <small>{status.name}</small>}</> : <>主机环境{current && <small>{current.name}</small>}</>}</h1>
        {running && <p className="health">部署在后台运行，关闭页面后可回来查看。</p>}</div>
      {!creating && <GlassButton tint={.82} className="quiet" disabled={refreshing} aria-busy={refreshing}
        onClick={reload}><RefreshCw />{refreshing ? "正在刷新…" : "刷新状态"}</GlassButton>}
    </div>}
    {editing && current && !running && <button className={css.link} onClick={()=>edit(false)}>返回主机环境</button>}
    {error && <p className="incident" role="alert">{error}</p>}
    {running && <section className={css.card+" "+css.progressPanel}>
      <TaskProgress {...status} stale={!!error}/>
    </section>}
    {!running && !hosts && !error && <p role="status">正在检查本机环境…</p>}
    {!running && status && status.state !== "idle" && (!status.name || !hosts?.some(h=>h.name===status.name)) &&
      <section className={css.card+" "+css.progressPanel}><TaskProgress {...status}/></section>}
    {configuring ? <Wizard key={current?.name || "new"} host={current}
      started={()=>{
        setStatus({state:"running",step:"正在检查配置"}); edit(false); select(""); reload();
      }}/> : !running && current && <Detail key={current.name} revision={revision} host={current} refresh={reload} resume={()=>{select(current.name);edit(true);}} />}
    {!running && !configuring && managed.length>1 && <section className={css.card}>
      <h2>{current ? "切换已有环境" : "打开哪个主机环境？"}</h2>
      {managed.map(h=><button className={css.hostRow} key={h.name} aria-pressed={h.name===current?.name}
        onClick={()=>select(h.name)}><strong>{title(h)}</strong><span>{state(h)}</span><ChevronRight /></button>)}
    </section>}
    {!running && original && <details className={css.original} onToggle={e=>setShowOriginal(e.currentTarget.open)}>
      <summary>原有 NY 环境（只读）</summary>
      {showOriginal && <Detail revision={revision} host={original} refresh={reload} resume={()=>{}}/>}
    </details>}
  </main>;
}
