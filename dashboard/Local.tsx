import Maintenance from "./Maintenance";
import { useEffect, useState } from "react";
import { Link, useLocation } from "react-router";
import { Check, ChevronRight, Copy, Monitor, Plus, RefreshCw, ShieldCheck } from "lucide-react";
import { api, stages, type DeploymentState } from "./api";
import Picker from "./Picker";
import css from "./Console.module.css";

interface Status { state: DeploymentState; name?: string; step?: string; message?: string; record_error?: boolean }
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
interface Preview {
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
interface Options { groups?: {label:string; value:string}[]; dependencies?: boolean }
interface Switch {ticket:string; before:string; after:string}
const labels: Record<string, string> = {
  account:"专用账号目录", app:"浏览器入口", webrtc:"浏览器防护", listener:"专用连接",
  reject:"全局拒绝规则", tun:"TUN 已开启", ipv6:"代理配置禁用 IPv6", dns_ipv6:"代理 DNS 禁用 IPv6",
};
export const exitNotice = "通过专用代理访问 api.ipify.org 和 api6.ipify.org，对方可见来源。若 IPv6 握手提前中断且本机条件符合，会向同一代理额外请求两次 IPv6 隧道和一次 IPv4 对照，均不发送 TLS 数据。";
const title = (h: Host) => h.kind === "ny" ? "NY" : h.name;
const state = (h: Host) => h.last?.record_error ? "部署记录异常" : h.retired ? "入口已卸载" : !h.ready ? h.resume && !h.saved ? "待继续" : "入口不完整" :
  h.checks.listener === false || h.checks.reject === false ? "请检查网络" :
  Object.values(h.checks).includes(false) ? "请检查防护" :
  Object.keys(labels).some(k => (k !== "app" || h.kind === "managed") && h.checks[k] !== true) ? "部分检查无法确认" : h.kind === "ny" ? "已识别 · 只读" : "离线检查通过";

function useHosts(revision:number) {
  const [hosts, setHosts] = useState<Host[]>();
  const [status, setStatus] = useState<Status>();
  const [error, setError] = useState("");
  useEffect(() => {
    const controller = new AbortController();
    const {signal} = controller;
    let timer:number;
    async function load() {
      try {
        const progress = await api<Status>("local/status", {}, signal);
        if (signal.aborted) return;
        setStatus(progress);
        if (progress.state === "running") timer = window.setTimeout(load, 1000);
        else {
          const result = await api<{hosts:Host[]}>("local/list", {}, signal);
          if (signal.aborted) return;
          setHosts(result.hosts);
        }
        setError("");
      } catch(e) {
        if (signal.aborted) return;
        setError((e as Error).message + " 将自动重试，也可手动刷新。");
        timer = window.setTimeout(load, 2500);
      }
    }
    load();
    return () => {controller.abort(); clearTimeout(timer);};
  }, [revision]);
  return {hosts, status, error, setStatus};
}

export function LocalCard({revision}: {revision:number}) {
  const {hosts, status, error} = useHosts(revision);
  const running = status?.state === "running";
  return <section className={css.card + " " + css.line} aria-label="主机隔离">
    <h2><Monitor />主机隔离</h2>
    <span>{error ? "读取失败" : status?.record_error || hosts?.some(h=>h.last?.record_error) ? "部署记录异常" : running ? "部署中" : !hosts ? "正在查看本机…" :
      hosts.length ? hosts.map(title).join(" · ") : "尚未创建"}</span>
    <span className={css.hostDetail}>这台 Mac 上的专用 Chrome 和 Claude Code</span>
    <Link className={css.link + " " + css.push} to="/local">{running ? "查看进度" : "管理环境"}<ChevronRight /></Link>
  </section>;
}

export function Command({value}:{value:string}) {
  const [note, setNote] = useState("");
  return <div className={css.command}><code>{value}</code>
    <button className={css.link} onClick={async()=>{
      try {await navigator.clipboard.writeText(value); setNote("已复制");}
      catch {setNote("请选中复制");}
    }}><Copy />{note || "复制"}</button></div>;
}

function NetworkHelp() {
  return <details><summary>如何准备网络？</summary>
    <p>1. 打开 Clash Verge，在「订阅」导入已获授权的配置，选中它并更新。打开「代理」，确认有包含可用节点的选择组。</p>
    <p>2. 在组内选好节点，向出口提供方确认固定公网 IPv4。这里选择整个组，切换节点可能导致出口不符。</p>
    <p>3. 选规则模式。在订阅的规则编辑器将 Anthropic 域名、IPv4 和 IPv6 拒绝规则放到所有分流和兜底规则之前，保存并重新加载。若缺少规则，按下方清单请网络管理员补齐。</p>
    <p>4. 在设置里核对 TUN 和 IPv6。更改会影响整台 Mac，请先确认维护时间。网页不会替你改这些开关。</p>
    <RuleList />
  </details>;
}

function RuleList() {
  const [rules, setRules] = useState("");
  return rules ? <pre className={css.policy}>{rules}</pre> :
    <button type="button" className={css.link} onClick={()=>api<{rules:string[]}>("local/policy")
      .then(data=>setRules(data.rules.join("\n"))).catch(()=>setRules("无法读取规则清单，请刷新。"))}>查看所需规则</button>;
}

function Detail({host, resume, refresh}:{host:Host; resume:()=>void; refresh:()=>void}) {
  const [active, setActive] = useState<Host>();
  const [change, setChange] = useState<Switch>();
  const [message, setMessage] = useState("");
  const [busy, setBusy] = useState(false);
  const [onlineConsent, setOnlineConsent] = useState(false);
  const row = active ?? host;
  async function act(action:"verify"|"link-preview"|"link") {
    setBusy(true); setMessage("");
    try {
      if (action === "verify") {
        setActive(undefined);
        setOnlineConsent(false);
        setActive(await api<Host>("local/verify",{name:host.name,confirmed:host.kind==="managed" || onlineConsent}));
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
  return <section className={css.card}>
    <div className={css.heading}><h2><ShieldCheck />{title(row)}</h2><strong>{state(row)}</strong></div>
    {row.ready && <Link className={css.link} to={"/accept/host/"+row.name}>登录前后验收<ChevronRight /></Link>}
    {row.kind === "managed" && row.resume && row.saved && <Maintenance kind="host" name={row.name} refresh={refresh} />}
    {row.kind === "ny" && <p>原装环境，只读查看。保留原账号、浏览器和命令。</p>}
    {row.last && row.last.state !== "idle" && <p>上次部署 · {stages[row.last.state]}　{row.last.message}</p>}
    {row.retired && <p>已保留账号与浏览器数据。选择「维护 → 预览更新与修复」即可恢复入口。</p>}
    {!row.ready && !row.retired && <p className={css.gate}>{row.resume ? "继续时保留已经完成的步骤，未保存的内容需重新填写。" :
      "请检查原配置、入口和权限。不会覆盖现有文件。"}</p>}
    {row.resume && !row.retired && (!row.ready || row.last?.state !== "complete") &&
      <div className={css.buttons}><button className={css.primary} onClick={resume}>继续部署</button></div>}
    {row.launcher && <>
      <h3>在 Orca 使用</h3>
      <p>新建本机 Claude 配置档，把下面的完整路径填入可执行文件。无需再加 cc。选中该配置档，新开会话后本人确认账号。</p>
      <Command value={row.launcher} />
      <h3>打开专用 Chrome</h3>
      {row.checks.app ? <p>在启动台搜索「Claude Chrome - {row.name}」。</p> :
        <Command value={'"' + row.chrome?.replace(/["$`\\]/g, "\\$&") + '" chrome open'} />}
    </>}
    {row.ready && <><h3>系统链接</h3>
    <p>{row.default === null ? "无法确认归属" : row.default ? "当前接收 claude-cli:// 链接" : "当前未接管链接"} · 全机仅一个默认入口</p>
    {row.kind === "managed" && row.ready && row.default !== null && (!row.default || row.restore) &&
      (!change ? <button className={css.link} disabled={busy} onClick={()=>act("link-preview")}>
        {row.default ? "恢复上一个处理器" : "设为默认入口"}</button> :
        <div className={css.maintenance} data-required="true"><strong>{change.before} → {change.after}</strong>
          <p>所有 claude-cli:// 链接将交给新入口并通过终端打开。普通网页不受影响。请按 macOS 提示确认。</p>
          <div className={css.buttons}><button className="quiet" disabled={busy} onClick={()=>setChange(undefined)}>取消</button>
            <button className={css.primary} disabled={busy} onClick={()=>act("link")}>确认切换</button></div></div>)}
    </>}
    {row.saved && <><h3>当前检查</h3>
    <p>本机检查不验证登录和 Orca 绑定。联网验证时，{exitNotice}Chrome WebRTC 实测请进入「登录前后验收」。</p>
    <ul className={css.checks}>{Object.entries(labels).filter(([key])=>
      key!=="app" || row.kind==="managed").map(([key,label])=>
      <li key={key}>{label}<span data-state={row.checks[key] == null ? "idle" : row.checks[key] ? "complete" : "action_required"}>
        {row.checks[key] === undefined ? "未检查" : row.checks[key] === null ? "无法确认" : row.checks[key] ? "通过" : "请核对"}</span></li>)}</ul>
    {row.checks.webrtc === false && <p className={css.gate}>请退出该专用 Chrome，再从上方的专属入口打开以应用浏览器防护。</p>}
    {row.checks.listener === false && <p className={css.gate}>请在 Clash Verge 选回部署时的订阅，重新加载后刷新检查。</p>}
    {row.checks.reject === false && <p className={css.gate}>请先补齐拒绝规则并检查顺序，再验证出口。</p>}
    <NetworkHelp />
    {row.ipv6Probe && <p className={css.gate}>专用代理 IPv6 实测 · {row.ipv6Probe}</p>}
    {row.kind==="ny" && row.ready && <label className={css.check}>
      <input type="checkbox" checked={onlineConsent} disabled={busy} onChange={e=>setOnlineConsent(e.target.checked)}/>
      同意本次只读联网检查</label>}
    <div className={css.line}><p role="status">{row.online === null ? active ? "连接未就绪，未验证出口" : "公网出口未检查" :
      row.online ? "本次 IPv4 出口符合预期" : "IPv4 出口未通过，请检查所选节点"}</p>
      {row.ready && <button className={css.link + " " + css.push} disabled={busy || (row.kind==="ny" && !onlineConsent)} onClick={()=>act("verify")}>
        {busy ? "请稍候…" : "联网验证出口"}</button>}</div>
    </>}
    {message && <p role="status">{message}</p>}
  </section>;
}

function Wizard({host, started}:{host?:Host; started:()=>void}) {
  const [name, setName] = useState(host?.name ?? "");
  const [choice, setChoice] = useState("");
  const [ip, setIp] = useState("");
  const [options, setOptions] = useState<Options>();
  const [plan, setPlan] = useState<Preview>();
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [confirmed, confirm] = useState(false);
  async function load() {
    setBusy(true); setError(""); setPlan(undefined); confirm(false);
    try {
      const data = await api<Options>("local/options", host ? {resume:host.name} : {});
      setOptions(data);
      if (host && data.groups?.length) setChoice(data.groups[0].value);
      if (data.dependencies) setPlan(await api<Preview>("local/preview",{dependencies:true}));
    } catch(e) {setError((e as Error).message);}
    finally {setBusy(false);}
  }
  useEffect(()=>{load();},[]);
  useEffect(()=>{
    if (!plan?.ticket) return;
    const timer = setTimeout(()=>{
      setPlan(undefined);
      confirm(false);
      setError("预览已过期，请重新预览。");
    }, 15 * 60 * 1000);
    return ()=>{
      clearTimeout(timer);
      api("local/cancel", {ticket:plan.ticket}).catch(()=>{});
    };
  }, [plan]);
  async function submit() {
    if (busy) return;
    setBusy(true); setError("");
    try {
      if (!plan) {
        const request = {name, resume:!!host, ...(!host?.saved ? {choice_id:choice,egress_ip:ip} : {})};
        setPlan(await api<Preview>("local/preview",request));
      } else if (plan.ticket) {
        await api("local/run",{ticket:plan.ticket,maintenance:plan.maintenance && confirmed,
          package:confirmed ? plan.package : undefined});
        started();
      } else await load();
    } catch(e) {setError((e as Error).message); setPlan(undefined); confirm(false);}
    finally {setBusy(false);}
  }
  const step = plan?.action === "publish" ? 3 : options?.groups && !plan?.package ? 2 : 1;
  const consent = plan?.maintenance || plan?.package;
  return <div className={css.layout}>
    <form autoComplete="off" onSubmit={e=>{e.preventDefault();submit();}}>
      <fieldset className={css.card} disabled={busy}>
        <h2>{plan ? plan.package ? "准备应用" : plan.maintenance ? "添加专用连接" :
          plan.action === "reload" ? "等待重新加载" : "确认部署" : host ? "继续部署" : "创建独立环境"}</h2>
        {!plan && options?.groups && <>
          {host ? <p>环境 · {host.name}　原出口 · {options.groups[0].label}</p> :
          <><label>环境名称<input required value={name} maxLength={32} placeholder="例如 work"
            pattern="[a-z][a-z0-9]*(?:-[a-z0-9]+)*" onChange={e=>setName(e.target.value)} /></label>
          <p>以小写字母开头，可用数字和连字符。名称会出现在应用和命令中。</p></>}
          {!host?.saved ? <>{!host && <Picker name="choice" label="从当前订阅选择出口" options={options.groups} searchable
            placeholder="选择已有代理组" value={choice} onSelect={setChoice} />}
            <label>预期公网 IPv4<input required maxLength={15} value={ip} inputMode="decimal" onChange={e=>setIp(e.target.value)} /></label>
            <p>填写出口提供方给出的地址。实际地址不符就停止，不会自动换组。</p></> :
            <p>保留原账号、浏览器目录和已保存的网络设置。</p>}
          <p>端口和专用目录将自动安排。预览不会写入或联网。</p>
        </>}
        {plan && <>
          {plan.package ? <><p>需要 {plan.package}。先确认这一项，安装完成后再继续。</p>
            <p>{plan.missing[0].source} → {plan.missing[0].destination}</p></> :
            <p>{name} · {options?.groups?.find(item=>item.value===choice)?.label ?? "已有出口"} · 自动分配端口 {plan.port}</p>}
          {plan.maintenance && <div className={css.maintenance} data-required="true">
            <p>将备份并修改当前订阅的扩展。可能中断正在使用的 VM 和本机网络。</p>
            {plan.cloned && <p>会为当前订阅单独复制共享扩展。</p>}
            {plan.inherited && <p>保留继承的连接列表，上游更新后请重新核对。</p>}
            <p>{plan.relaunch ? "请先完全退出 Clash Verge，写入后再重新打开。" : "写入后，请在 Clash Verge 重新加载当前订阅。"}</p>
          </div>}
          {plan.action === "reload" && <p>连接已写入，请在 Clash Verge 重新加载当前订阅，再检查一次。</p>}
          {plan.action === "publish" && <>
            <p>通过专用连接访问 ipify。地址符合预期后，保存私有配置并登记专用 Chrome 和 Claude Code 入口。</p>
            <p>不会替你登录、绑定 Orca 或更改系统链接。</p>
            {(!plan.tun || !plan.ipv6) && <p className={css.gate}>请核对 TUN 和 IPv6 设置。部署不会替你修改系统网络，诊断仍会提示未通过。</p>}
          </>}
          {consent && <label className={css.check}><input type="checkbox" checked={confirmed} onChange={e=>confirm(e.target.checked)} />
            {plan.package ? "同意下载并安装或打开安装窗口" : "确认现在可以维护共享网络"}</label>}
        </>}
        {error && <p role="alert" className={css.error}>{error}</p>}
        <NetworkHelp />
        <div className={css.buttons}>
          {plan && !plan.package && <button type="button" className="quiet" onClick={()=>{setPlan(undefined);confirm(false);}}>返回修改</button>}
          {!plan && !options?.groups ? <button type="button" className={css.primary} onClick={load}>{busy ? "正在检查…" : "重新检测"}</button> :
            <button type="submit" className={css.primary} disabled={!!consent && !confirmed}>
              {busy ? "请稍候…" : !plan ? "预览部署" : plan.package ? "准备此应用" : plan.maintenance ? "备份并添加连接" :
                plan.action === "reload" ? "重新检测" : "验证并部署"}</button>}
        </div>
      </fieldset>
    </form>
    <aside><section className={css.route}><h2>部署步骤</h2><ol>
      {["准备应用与订阅", "选择出口并确认变更", "验证出口，发布入口"].map((label, i) =>
        <li key={label} data-filled={i < step} aria-current={i + 1 === step ? "step" : undefined}>
          <span>第{"一二三"[i]}步</span><strong>{label}</strong>
        </li>)}
    </ol><div className={css.routeActions}><p>仅在这台 Mac 创建独立账号目录和浏览器数据。仍使用当前 macOS 用户权限。</p></div></section></aside>
  </div>;
}

export default function Local() {
  const [revision, refresh] = useState(0);
  const {hosts, status, error, setStatus} = useHosts(revision);
  const [selected, select] = useState("");
  const [editing, edit] = useState(Boolean(useLocation().state?.create));
  const reload = ()=>refresh(n=>n+1);
  const running = status?.state === "running";
  const current = hosts?.find(h=>h.name === (selected || status?.name)) ?? hosts?.[0];
  return <main className="wrap">
    <div className="page-head">
      <div><h1>主机隔离</h1><p className="health">管理这台 Mac 的专用浏览器和命令入口</p></div>
      <Link className={css.link} to="/checkup">环境体检与恢复</Link>
      {editing && !running ? <button className="quiet" onClick={()=>edit(false)}>返回环境列表</button> :
        <button className="quiet" onClick={reload}><RefreshCw />刷新检查</button>}
    </div>
    {error && <p className="incident" role="alert">{error}</p>}
    {running && <section className={css.card} role="status"><h2>{status.name} · {status.step}</h2><p>{status.message || "部署在后台运行。刷新页面可以继续查看进度。"}</p></section>}
    {!running && !editing && status && status.state !== "idle" && (!status.name || !hosts?.some(h=>h.name===status.name)) &&
      <section className={css.card} role="status"><h2>{status.step} · {stages[status.state]}</h2><p>{status.message}</p></section>}
    {!running && (editing ? <Wizard host={selected ? current : undefined} started={()=>{
      setStatus({state:"running",step:"正在复核预览"}); edit(false); select(""); reload();}} /> :
      <div className={css.layout + " " + css.hostLayout}><section className={css.card}>
        <div className={css.heading}><h2>本机环境</h2><button className={css.primary} onClick={()=>{select("");edit(true);}}><Plus />新建环境</button></div>
        {hosts?.map(h=><button className={css.hostRow} key={h.name} aria-pressed={h.name===current?.name}
          onClick={()=>select(h.name)}><strong>{title(h)}</strong><span>{state(h)}</span>
          {h.name===current?.name ? <Check /> : <ChevronRight />}</button>)}
        {!hosts?.length && <p>{hosts ? "还没有专用环境。新建时不会改动日常账号和 Chrome。" : "正在查看本机环境…"}</p>}
      </section>
      {current && <Detail key={current.name + revision} host={current} refresh={reload} resume={()=>{select(current.name);edit(true);}} />}
      </div>)}
  </main>;
}
