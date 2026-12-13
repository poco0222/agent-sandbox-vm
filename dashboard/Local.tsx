import { GlassAccordion, GlassAccordionItem, GlassAccordionTrigger, GlassAccordionContent } from "./liquid-glass/glass-accordion";
import {GlassButton} from "./liquid-glass/glass-button";
import { DeployAction, FirstHop, SetupFields, StepBar, TaskProgress, RouteSummary, type Subscription } from "./Deployment";
import { useExitProbe, type Exit } from "./useExitProbe";
import { hostAction } from "./request";
import { Acceptance, Command, Help, exitNotice } from "./Care";
import Maintenance from "./Maintenance";
import { useEffect, useRef, useState } from "react";
import { State } from "./components.jsx";
import { Link } from "react-router";
import { ChevronRight, LoaderCircle, RefreshCw, ShieldCheck } from "lucide-react";
import { api, type DeploymentState, type Progress } from "./api";
import Picker from "./Picker";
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
  chrome?: string;
  default: boolean | null;
  restore?: boolean;
  online: boolean | null;
  ipv6Probe?: string;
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
  incompleteChecks(h) ? "部分检查无法确认" : h.kind === "ny" ? "已识别 · 只读" : "离线检查通过";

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
  const [expanded, setExpanded] = useState<string[]>();
  return <DetailContent key={revision} {...props} expanded={expanded} setExpanded={setExpanded}/>;
}

function DetailContent({host, resume, refresh, expanded, setExpanded}:DetailProps & {
  expanded?:string[]; setExpanded:(value:string[])=>void;
}) {
  const [active, setActive] = useState<Host>();
  const [change, setChange] = useState<Switch>();
  const [message, setMessage] = useState("");
  const [busy, setBusy] = useState(false);
  const row = active ?? host;
  async function act(action:"verify"|"link-preview"|"link") {
    setBusy(true); setMessage("");
    try {
      if (action === "verify") {
        setActive(undefined);
        setActive(await api<Host>("local/verify",{name:host.name,confirmed:true}));
      }
      if (action === "link-preview") setChange(await api<Switch>("local/link-preview",{name:host.name,restore:host.default}));
      if (action === "link") {
        await api("local/link",{ticket:change?.ticket,confirmed:true});
        setMessage("已核对系统默认处理器。"); setActive(undefined); refresh();
      }
    } catch(e) { setMessage((e as Error).message); setChange(undefined); if(action === "verify") setActive(undefined); }
    finally {setBusy(false); if(action === "link") setChange(undefined);}
  }
  if (host.last?.record_error) return <section className={css.card}>
    <h2>{title(host)} · 部署记录异常</h2>
    <p className={css.gate} role="alert">{host.last.message}</p>
  </section>;
  const failed = row.saved && failedChecks(row);
  return <section className={css.card}>
    <div className={css.heading}><h2><ShieldCheck />{title(row)}</h2>
      <State tone={!row.ready || row.retired ? "attention" : failed ? "problem" : incompleteChecks(row) ? "attention" : "good"}>{state(row)}</State></div>
    {row.kind === "ny" && <p>原装环境，只读查看。保留原账号、浏览器和命令。</p>}
    {row.last && row.last.state !== "idle" && row.last.state !== "complete" && <TaskProgress {...row.last}/>}
    {row.retired && <p>已保留账号与浏览器数据。选择「维护 → 预览更新与修复」即可恢复入口。</p>}
    {!row.ready && !row.retired && <p className={css.gate}>{row.resume ? "继续部署会保留已完成的步骤。" :
      "请检查原配置、入口和权限。不会覆盖现有文件。"}</p>}
    {row.resume && !row.retired && (!row.ready || row.last?.state !== "complete") &&
      <div className={css.buttons}><GlassButton material="tinted" className={css.primary} onClick={resume}>继续部署</GlassButton></div>}
    {row.checks.webrtc === false && <p className={css.gate}>退出该专用 Chrome，再从专属入口打开以应用浏览器防护。</p>}
    {row.checks.listener === false && <p className={css.gate}>请在 Clash Verge 选回部署时的订阅，重新加载后刷新检查。</p>}
    {row.checks.reject === false && <p className={css.gate}>请先补齐拒绝规则并检查顺序，再验证出口。</p>}
    {row.ready && <Acceptance kind="host" name={row.name} disabled={busy} onTest={()=>setActive(undefined)} />}
    <GlassAccordion variant="tiles" multiple value={expanded ?? (failed ? ["connection"] : [])}
      onValueChange={setExpanded} tint={.88} bounce={false} className={css.settings}>
      {row.launcher && <GlassAccordionItem value="launcher">
        <GlassAccordionTrigger>在 Orca 使用与打开专用 Chrome</GlassAccordionTrigger>
        <GlassAccordionContent>
          <p>新建本机 Claude 配置档，把下面的完整路径填入可执行文件。无需再加 cc。新开会话后用 /status 查看账号。</p>
          <Command value={row.launcher} />
          <h3>打开专用 Chrome</h3>
          {row.checks.app ? <p>在启动台搜索「Claude Chrome - {row.name}」。</p> :
            <Command value={'"' + row.chrome?.replace(/["$`\\]/g, "\\$&") + '" chrome open'} />}
        </GlassAccordionContent>
      </GlassAccordionItem>}
      {row.ready && <GlassAccordionItem value="links">
        <GlassAccordionTrigger>系统链接</GlassAccordionTrigger>
        <GlassAccordionContent>
          <p>{row.default === null ? "无法确认归属" : row.default ? "当前接收 claude-cli:// 链接" : "当前未接管链接"} · 全机仅一个默认入口</p>
          {row.kind === "managed" && row.default !== null && (!row.default || row.restore) &&
            (!change ? <button className={css.link} disabled={busy} onClick={()=>act("link-preview")}>
              {row.default ? "恢复上一个处理器" : "设为默认入口"}</button> :
              <div className={css.maintenance} data-required="true"><strong>{change.before} → {change.after}</strong>
                <p>所有 claude-cli:// 链接将交给新入口并通过终端打开。普通网页不受影响。请按 macOS 提示确认。</p>
                <div className={css.buttons}><GlassButton tint={.82} className="quiet" disabled={busy} onClick={()=>setChange(undefined)}>取消</GlassButton>
                  <GlassButton material="tinted" className={css.primary} disabled={busy} onClick={()=>act("link")}>确认切换</GlassButton></div></div>)}
        </GlassAccordionContent>
      </GlassAccordionItem>}
      {row.saved && <GlassAccordionItem value="connection">
        <GlassAccordionTrigger>连接设置与单独验证出口</GlassAccordionTrigger>
        <GlassAccordionContent>
          <p>{exitNotice}此操作只检查代理出口。</p>
          <ul className={css.checks}>{Object.entries(labels).filter(([key])=>
            key!=="app" || row.kind==="managed").map(([key,label])=>
            <li key={key}>{label}<span data-state={row.checks[key] == null ? "idle" : row.checks[key] ? "complete" : "action_required"}>
              {row.checks[key] === undefined ? "未检查" : row.checks[key] === null ? "无法确认" : row.checks[key] ? "通过" : "请核对"}</span></li>)}</ul>
          <NetworkHelp />
          {row.ipv6Probe && <p className={css.gate}>专用代理 IPv6 实测 · {row.ipv6Probe}</p>}
          <div className={css.line}><p role="status">{row.online === null ? active ? "连接未就绪，未验证出口" : "公网出口未检查" :
            row.online ? "本次 IPv4 出口符合预期" : "IPv4 出口未通过，请检查所选节点"}</p>
            {row.ready && <button className={css.link + " " + css.push} disabled={busy} onClick={()=>act("verify")}>
              {busy ? "请稍候…" : "联网验证出口"}</button>}</div>
        </GlassAccordionContent>
      </GlassAccordionItem>}
    </GlassAccordion>
    {row.kind === "managed" && row.resume && row.saved && <Maintenance kind="host" name={row.name} refresh={refresh} />}
    {message && <p role="status">{message}</p>}
  </section>;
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
  const probe = useExitProbe(host?.saved ? "" : selected, true);
  function edited() {
    setError("");
    probe.refresh();
  }
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [controller] = useState(()=>new AbortController());
  const {signal} = controller;
  async function load() {
    setBusy(true); setError(""); setPlan(undefined); setNode("");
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
      <h1>{host ? "继续部署主机环境" : "部署主机环境"}</h1>
      <p>直接在这台 Mac 上运行，使用专用的浏览器、账号目录和命令入口。</p>
    </header>
    {!host?.saved && !plan?.package && <StepBar current={plan ? 4 : probe.step}
      back={busy || plan ? undefined : step=>{setError("");probe.setStep(step);}}/>}
    <form id="host-form" ref={probe.form} onChange={edited} method="post" autoComplete="off" spellCheck={false} onSubmit={e=>{e.preventDefault();submit();}}>
      <fieldset disabled={busy}>
        {!host?.saved && <div hidden={!!plan}>
          <input type="hidden" name="env" value={name} />
          <SetupFields probe={probe} onServer={setServer}>
          <FirstHop first={first} setFirst={setFirst} invalidate={edited}>
            {source ? <>
              <input type="hidden" name="subscription" value={source.id} />
              <Picker name="node" label={source.label} options={source.nodes.map(value=>({label:value,value}))} searchable
                placeholder="选择首跳节点" value={node} onSelect={setNode} />
            </> : !error && <p role="status">{busy ? "正在检测…" : "未找到可用的订阅节点，可切换到首跳 VPS。"}</p>}
            <div className={css.sources}>
              <button type="button" className={css.link} aria-busy={busy && probe.step===1} onClick={load}><RefreshCw />{busy && probe.step===1 ? "正在检测…" : "重新检测"}</button>
            </div>
          </FirstHop>
          </SetupFields>
        </div>}
        {maintenance && plan && (busy || plan.action==="reload") && <TaskProgress {...maintenance}/>}
        <section className={css.card} ref={confirmation} tabIndex={plan ? -1 : undefined}
          aria-label={plan ? "确认主机部署操作" : undefined} hidden={!!maintenance && busy && plan?.maintenance}>
        {host?.saved && !plan && <p>保留原账号、浏览器目录和已保存的网络设置。</p>}
        {plan && !(maintenance && plan.action==="reload") && <h2>{plan.package ? "准备应用" : plan.maintenance ? "更新当前配置的扩展" : "等待重新加载"}</h2>}
        {plan && <>
          {plan.package ? <><p>需要 {plan.package}。先确认这一项，安装完成后再继续。</p>
            <p>{plan.missing[0].source} → {plan.missing[0].destination}</p></> :
            <p>专用入口 · {name}　自动分配端口 {plan.port}</p>}
          {plan.maintenance && <div className={css.maintenance} data-required="true">
            <p>将备份当前配置的扩展，保存双跳节点和专用监听，添加 Anthropic 防直连规则。其他入口的相关访问会被拦截，重载可能短暂中断网络。</p>
            {plan.cloned && <p>会为当前订阅单独复制共享扩展。</p>}
            {plan.inherited && <p>保留继承的连接列表，上游更新后请重新核对。</p>}
            <p>{plan.relaunch ? "请先完全退出 Clash Verge，写入后再重新打开。" : "写入后，请在 Clash Verge 重新加载当前配置。"}</p>
          </div>}
          {plan.action === "reload" && !maintenance && <p>{plan.message || "连接已写入，请在 Clash Verge 重新加载当前配置，再检查一次。"}</p>}
        </>}
        {error && <p role="alert" className={css.error}>{error}</p>}
        <NetworkHelp />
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
    {!plan && (ready || !host?.saved) && <DeployAction host server={server} probe={host?.saved ? undefined : probe} disabled={busy || (!host?.saved && !selected)} submitting={busy}
      text={busy ? "正在检测…" : host ? "继续部署" : "一键部署主机环境"}
      hint={host?.saved ? "通过原专用连接复核出口。" : "经首跳和落地 VPS 向 IPinfo 查询出口和时区，部署时自动配置 Clash 分流。"} />}
    </div>
    <RouteSummary host probe={probe} saved={host?.saved} name={name} node={selected} custom={first !== null} server={server} waiting={!source} result={plan}/>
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
      <div><h1>{running ? <>正在部署主机环境{status.name && <small>{status.name}</small>}</> : "主机环境"}</h1>
        <p className="health">{running ? "部署在后台运行，关闭页面后可回来查看。" : "直接在这台 Mac 上运行，使用专用的浏览器、账号目录和命令入口。"}</p></div>
      {!creating && <GlassButton tint={.82} className="quiet" disabled={refreshing} aria-busy={refreshing}
        onClick={reload}><RefreshCw />{refreshing ? "正在刷新…" : "刷新状态"}</GlassButton>}
    </div>}
    {editing && current && !running && <button className={css.link} onClick={()=>edit(false)}>返回主机环境</button>}
    {error && <p className="incident" role="alert">{error}</p>}
    {running && <section className={css.card+" "+css.progressPanel}>
      {status.name && <StepBar current={4}/>}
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
    {!running && original && <details className={css.card} onToggle={e=>setShowOriginal(e.currentTarget.open)}>
      <summary>查看原有 NY 环境（只读）</summary>
      {showOriginal && <Detail revision={revision} host={original} refresh={reload} resume={()=>{}}/>}
    </details>}
    {!running && <div className={css.footLinks}><Link className={css.link} to="/checkup">缓存与备份</Link></div>}
  </main>;
}
