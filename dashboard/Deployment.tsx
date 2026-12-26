import {useNavigationLock} from "./Care";
import {GlassButton} from "./liquid-glass/glass-button";
import {createInputController} from "@ui-sdk/react/input";
import { useLayoutEffect, useEffect, useRef, useState, type ReactNode } from "react";
import { Link, useLocation, useNavigate } from "react-router";
import { ArrowLeft, ArrowRight, ArrowUpRight, Check, ChevronRight, CircleAlert, CirclePause, Link2, LoaderCircle, RefreshCw } from "lucide-react";
import { api, simulation, stages, type DeploymentState, type Progress } from "./api";
import {demoEnv, firstExample, landingExample} from "./simulation.js";
import { useExitProbe, type Exit, type ExitProbe } from "./useExitProbe";
import { exitRegion, rememberExit } from "./panel.js";
import { routePrompt, routeExit, suggestVM, vmNameError, canRebind, vmRetry, vmStatusRequest, nodeFileError, vmAction } from "./request";
import Picker from "./Picker";
import { parseLandingInput } from "./landing";
import {action} from "./Glass";
import {GlassLayer, GlassSwap} from "./liquid-glass/glass-layer";
import {GlassTabs} from "./liquid-glass/glass-tabs";
import {GlassInput, type GlassInputProps} from "./liquid-glass/glass-input";
import {GlassCounter} from "./liquid-glass/glass-counter";
import {Checkbox} from "./liquid-glass/controls/Checkbox";
import {GlassSelect} from "./liquid-glass/glass-select";
import Globe from "./Globe.jsx";
import css from "./Console.module.css";
import vm from "./Deployment.module.css";
import {processed, vmPhases, vmProgress, type Step} from "./vmProgress";
import VMAssembly from "./VMAssembly";

type Choice = {value:string; label:string};
export interface Subscription { id: string; label: string; nodes: string[] }
interface Preview extends Exit {
  ticket: string; summary: string; requires_maintenance: boolean; landing_server?: string;
  host_maintenance: boolean; vm_maintenance: boolean; mounts: string[]; host_port: number;
  ports: { SSH_LOCAL_PORT: number; BROWSER_VNC_PORT: number };
}

const protocols = [
  {value:"socks5", label:"SOCKS5"}, {value:"http", label:"HTTP"},
  {value:"wireguard", label:"WireGuard"}, {value:"hysteria2", label:"Hysteria2"},
  {value:"ss", label:"Shadowsocks"}, {value:"trojan", label:"Trojan"},
  {value:"vless", label:"VLESS"}, {value:"vmess", label:"VMess"},
];
const ciphers = ["aes-128-gcm","aes-256-gcm","chacha20-ietf-poly1305","2022-blake3-aes-128-gcm","2022-blake3-aes-256-gcm"]
  .map(value => ({value, label:value}));

export const fieldOptics = {shadow:.42, shadowSoftness:1.35, shadowOffset:.7, saturation:1.2};
// The canvas checkbox expects a resolved CSS color, not a var() expression.
const checkboxColor = getComputedStyle(document.documentElement).getPropertyValue("--accent").trim();

function Field({label, name, ...props}: GlassInputProps & {label:string; name:string}) {
  return <div className={css.field}>
    <label htmlFor={name}>{label}</label>
    <GlassInput {...props} className={css.input} optics={fieldOptics} size="lg" id={name} name={name} clearLabel={"清空"+label}/>
  </div>;
}

export function PracticeLink({host=false}:{host?:boolean}) {
  return <a className={css.practice} href={host ? "/simulation#host" : "/simulation"} target="_blank"
    rel="noopener noreferrer" aria-label={"用示例演练"+(host ? "主机" : "VM")+"部署（新标签页）"}>
    用示例演练<ArrowUpRight aria-hidden="true"/>
  </a>;
}

export function RouteSummary({probe, result, saved, disabled, hint, prompt}: {
  prompt?:string;
  probe:ExitProbe; result?:Partial<Exit>; saved?:boolean; disabled:boolean; hint?:string;
}) {
  const exit = routeExit<Partial<Exit>>(result, probe.result);
  const {checking, failure} = probe;
  const status = checking ? "正在检测…" : failure ? "检测未通过" : saved ? "沿用原出口" : prompt || "尚未实测";
  return <aside className={css.route} aria-label="公网出口">
    <div className={css.destination}><Globe meta={exit?.meta} historical={false} illustration /></div>
    <div className={css.outlet} data-phase={failure ? "failed" : checking ? "checking" : exit ? "measured" : "idle"}>
      <div className={css.heading}>
        <h2>公网出口</h2>
        {!result && !saved && (exit || failure || checking) &&
          <button type="button" disabled={disabled} aria-disabled={!!checking} aria-busy={!!checking}
            onClick={probe.retry}><RefreshCw/>重新检测出口</button>}
      </div>
      <div role="status" aria-atomic="true">
        <strong>{exit?.egress_ip || status}</strong>
        <p>{exit ? exit.timezone ? [exitRegion(exit.meta) || "地区未知",exit.timezone].join(" · ") : "专用代理本次实测 · 未检测业务流量" :
          failure || hint || (simulation ? "选好首跳并填入示例后，自动模拟出口检测" : saved ? "部署前将复核原有连接" : "填好后自动联网，通过 IPinfo 查询出口和时区")}</p>
      </div>
    </div>
  </aside>;
}

export function DeployAction({host=false, disabled, submitting, text, probe, onDeploy, hint}: {
  hint:string; host?:boolean; disabled:boolean; submitting:boolean; text:string; probe?:ExitProbe; onDeploy:()=>void;
}) {
  const pending = submitting || !!probe?.checking;
  const blocked = disabled || (!!probe && !probe.ready);
  return <div className={css.routeActions}>
    <button id={host ? "host-deploy" : "deploy"} type="button" aria-describedby={host ? "host-next" : "vm-next"} data-glass-host="" disabled={blocked}
      aria-busy={pending} onClick={()=>{
        if (!probe || probe.form.current?.reportValidity()) onDeploy();
      }}>
      {(!blocked || pending) && <GlassLayer material="clear" tint={.84} optics={action} droplet={pending ? "merged" : "apart"}/>}
      <GlassSwap>{probe?.checking ? "正在检测出口…" : text}</GlassSwap>
      <span data-glass-drop="" aria-hidden="true">
        {pending ? <LoaderCircle className={css.spinner}/> : <ArrowRight/>}
      </span>
    </button>
    <p id={host ? "host-next" : "vm-next"} className={css.routeHint} role="status">{pending ?
      "正在核对当前配置，请稍候。" : hint}</p>
  </div>;
}

export function NodePicker({source, node, onSelect, multiple=false}: {
  source?:Subscription; node:string; onSelect:(value:string)=>void; multiple?:boolean;
}) {
  const nodes = source?.nodes ?? [];
  return <>
    {!multiple && <input type="hidden" name="subscription" value={source?.id ?? ""}/>}
    <Picker key={source?.id} name="node" label={multiple || !source ? "首跳节点" : source.label}
      placeholder={source ? simulation?.host ? "选择示例节点" : "搜索或选择节点" : "请先选择订阅来源"}
      searchable={!simulation?.host} disabled={!nodes.length}
      options={nodes.map(value=>({value,label:value}))} value={node} onSelect={onSelect}/>
  </>;
}

export function FirstHop({first, setFirst, invalidate, children, vmClient=false}: {
  vmClient?:boolean;
  first:string|null; setFirst:(value:string|null)=>void; invalidate:()=>void; children:ReactNode;
}) {
  const custom = first !== null;
  return <section className={css.card}>
    <div className={css.heading}>
      <h2>首跳节点</h2>
      <GlassTabs className="segmented" aria-label="首跳来源" value={custom ? "vps" : "subscription"}
        options={[{value:"subscription",label:vmClient ? "本机代理" : "Clash 订阅"},{value:"vps",label:"首跳 VPS"}]}
        onValueChange={next=>{
          if (custom === (next==="vps")) return;
          invalidate();
          setFirst(next==="vps" ? "" : null);
        }}/>
    </div>
    {custom ? simulation ? <Sample first value={first}/> :
      <Landing first invalidate={invalidate} onServer={setFirst}/> : children}
  </section>;
}

function Sample({first=false,value}:{first?:boolean;value:string}) {
  const label = first ? "首跳 VPS" : "出口 VPS";
  return <label className={css.example}>
    {label}
    <input readOnly name={first?"first-link":"landing-link"} value={value} placeholder="点击填入示例，无需提供真实资料"/>
  </label>;
}

export function ExampleLanding({server,first,setServer,setFirst,invalidate}:{
  server:string;first:string|null;setServer:(value:string)=>void;setFirst:(value:string)=>void;invalidate:()=>void;
}) {
  return <section className={css.card+" "+css.demoLanding}>
    <Sample value={server}/>
    <button type="button" className="quiet" onClick={()=>{
      invalidate();
      if (first!==null) setFirst(firstExample);
      setServer(landingExample);
    }}>{first===null ? "填入示例落地" : "填入两跳示例"}</button>
  </section>;
}

export function Landing({first=false, onServer, invalidate}: {
  first?:boolean; onServer:(text:string)=>void; invalidate:()=>void;
}) {
  const field = (name:string) => first ? "first-"+name : name;
  const id = first ? "first" : "landing";
  const title = first ? "首跳 VPS" : "出口 VPS";
  const Container = first ? "div" : "section";
  const [mode,setMode] = useState("粘贴解析");
  const [feedback,setFeedback] = useState("");
  const [link] = useState(createInputController);
  function parse(input:HTMLInputElement, text:string) {
    try {
      const node = text ? parseLandingInput(text) : null;
      onServer(node ? node.server : "");
      setFeedback(node ? "已识别 " + node.type.toUpperCase() + (node.tls ? " + TLS" : "") : "");
      input.setCustomValidity("");
    } catch (e) {
      onServer("");
      input.setCustomValidity((e as Error).message);
      setFeedback((e as Error).message);
    }
  }
  const [protocol,setProtocol] = useState("socks5");
  const [cipher,setCipher] = useState(ciphers[0].value);
  const [tls,setTls] = useState(false);
  const [vision,setVision] = useState(false);
  const basic = ["socks5","http"].includes(protocol);
  const uuid = ["vless","vmess"].includes(protocol);
  return <Container className={first ? css.firstFields : css.card} data-paste={mode==="粘贴解析"} role="group" aria-label={title}>
    <div className={css.heading}>
      {!first && <h2>出口 VPS</h2>}
      <GlassSelect className={css.method} label={title+"配置方式"} value={mode}
        options={["粘贴解析","手动填写","导入文件"].map(label=>({value:label,label}))}
        onValueChange={next=>{
          if (!next || mode===next) return;
          invalidate();
          link.clear();
          setVision(false);
          setMode(next);
          setFeedback("");
          onServer("");
        }}/>
    </div>
    {mode==="粘贴解析" ? <>
      <GlassInput controller={link} className={css.paste} start={<Link2 aria-hidden="true"/>} optics={fieldOptics} size="lg" clearLabel={"清空"+title+"链接"}
        aria-label={title+" 节点链接"} key="link" type="password" id={id+"-link"} name={id+"-link"} required
        autoComplete="new-password" placeholder={first ? "粘贴首跳 VPS 的代理分享链接" : "粘贴出口 VPS 的代理分享链接"}
        onPaste={e=>{
          const text = e.clipboardData.getData("text").trim();
          if (/[\r\n]/.test(text) || text.length>49152) {
            e.preventDefault();
            invalidate();
            if (text.startsWith("[Interface]") && text.length<=49152) {
              link.setValue(text.replace(/\r\n?|\n/g,"\\n"));
            } else {
              link.clear();
              parse(e.currentTarget,text);
            }
          }
        }} onChange={e=>parse(e.currentTarget,e.currentTarget.value)} />
      <p role="status" className={feedback ? feedback.startsWith("已识别") ? css.parsed : css.error : ""}>
        {feedback}
      </p>
    </> : mode==="手动填写" ? <div className={css.fields}>
      <Picker label="代理协议" name={field("protocol")} value={protocol} options={protocols}
        onSelect={value => { invalidate(); setVision(false); setProtocol(value); }} />
      <Field label="连接地址" name={field("server")} required maxLength={253} placeholder="域名或 IPv4" onValueChange={value => onServer(value.trim())} />
      <Field label="端口" name={field("port")} type="number" min="1" max="65535" placeholder="443" required />
      {basic && <Field label="用户名（可选）" name={field("username")} maxLength={512} />}
      {protocol==="wireguard" ? <>
        <Field label="接口 IPv4" name={field("ip")} required placeholder="10.0.0.2" />
        <Field label="私钥" name={field("private-key")} type="password" required autoComplete="new-password" />
        <Field label="对端公钥" name={field("public-key")} required />
        <Field label="预共享密钥（可选）" name={field("pre-shared-key")} type="password" autoComplete="new-password" />
      </> : uuid ? <Field key="uuid" label="UUID" name={field("uuid")} type="password" autoComplete="new-password" maxLength={128} required />
        : <Field key="password" label={basic ? "密码（可选）" : "密码"} name={field("password")} type="password" autoComplete="new-password" maxLength={4096} required={!basic} />}
      {protocol === "ss" && <Picker label="加密方式" name={field("cipher")} options={ciphers} value={cipher}
        onSelect={value => { invalidate(); setCipher(value); }} />}
      {(basic || uuid) && <div className={css.option}><Checkbox name={field("tls")} label="启用 TLS" checked={tls} color={checkboxColor} onChange={value=>{invalidate();setVision(false);setTls(value);}}/></div>}
      {protocol==="vless" && tls && <><details><summary>Reality（可选）</summary>
        <Field label="Reality 公钥" name={field("pbk")} /><Field label="Short ID" name={field("sid")} /></details>
        <div className={css.option}><Checkbox name={field("vision")} label="XTLS Vision" checked={vision} color={checkboxColor} onChange={value=>{invalidate();setVision(value);}}/></div>
      </>}
      {(protocol === "trojan" || protocol==="hysteria2" || (tls && (basic || uuid))) &&
        <Field label="服务器名称（SNI，可选）" name={field("sni")} maxLength={253} />}
    </div> : <>
      <label>选择单节点配置<input type="file" id={id+"-file"} name={id+"-file"} required accept=".json,.yaml,.yml,.conf"
        onChange={e=>{
          const file = e.currentTarget.files?.[0];
          const error = file ? nodeFileError(file) : "";
          e.currentTarget.setCustomValidity(error);
          setFeedback(error);
          onServer(file && !error ? "已选择配置文件" : "");
        }}/></label>
      <p role="status" className={feedback ? css.error : ""}>{feedback || "支持 Mihomo 单节点 JSON、YAML 或 WireGuard 单对端 .conf，最多 48 KB。"}</p>
    </>}
  </Container>;
}

interface VMOptions {
  names?:string[];
  blocked?:boolean;
  onBusy?:(busy:boolean)=>void;
}

function Configuration({env, active, rebind, create, run, inspect, names=[], blocked, onBusy}: VMOptions & {
  env: string; active: boolean; rebind: boolean; create: boolean; run: (name:string, ticket:string) => void; inspect: (name:string) => void;
}) {
  const [controller] = useState(() => new AbortController());
  const {signal} = controller;
  const [draft,setDraft] = useState(()=>simulation ? demoEnv : suggestVM(names));
  const name = env || draft;
  const nameError = env || simulation ? "" : vmNameError(name,names);
  const [server,setServer] = useState("");
  const [clients,setClients] = useState<Choice[]>([]);
  const [client,setClient] = useState("");
  const [nodes,setNodes] = useState<Choice[]>([]);
  const [port,setPort] = useState("9090");
  const [copied,setCopied] = useState(false);
  const [secret] = useState(createInputController);
  const external = !!client && client!=="verge";
  const [subscriptions,setSubscriptions] = useState<Subscription[]>([]);
  const [subscription,setSubscription] = useState("");
  const [node,setNode] = useState("");
  const [first,setFirst] = useState<string|null>(null);
  const selected = first ?? node;
  const probe = useExitProbe(active && !nameError && !blocked && server ? selected : "");
  const [gate,setGate] = useState("");
  const [busy,setBusy] = useState("");
  useNavigationLock(busy==="run");
  const [preview,setPreview] = useState<Preview>();
  const [error,setError] = useState("");
  useLayoutEffect(()=>{
    onBusy?.(active && Boolean(busy || preview || probe.checking));
    return ()=>onBusy?.(false);
  },[active,busy,preview,probe.checking,onBusy]);
  const previewTitle = useRef<HTMLHeadingElement>(null);
  const nodeName = nodes.find(item=>item.value===node)?.label;
  const rule = "- "+JSON.stringify("IP-CIDR,"+probe.missingRule+"/32,"+nodeName+",no-resolve");
  const count = external ? nodes.length : subscriptions.reduce((total,item)=>total+item.nodes.length,0);
  function invalidate() {
    setPreview(undefined);
    setError("");
    setCopied(false);
  }
  function edited() {
    invalidate();
    probe.refresh();
  }
  function choose(item?: Subscription) {
    setSubscription(item?.id ?? "");
    setNode(!rebind && item?.nodes.length === 1 ? item.nodes[0] : "");
  }
  async function detect(preferred="", authorize=false) {
    edited();
    setBusy("detect");
    setSubscriptions([]);
    setNodes([]);
    choose();
    setGate("正在检测本机代理…");
    try {
      const auth = authorize ? {secret:secret.getValue(), port:preferred==="party" ? Number(port) : 9090} : {};
      if (external) secret.clear();
      const {clients} = await api<{clients:Choice[]}>("clients",{},signal);
      setClients(clients);
      const key = preferred || (clients.length>1 ? "" : clients[0]?.value ?? (rebind ? "" : "verge"));
      if (key && key!=="verge" && !clients.some(item=>item.value===key)) {
        setClient("");
        setGate("所选代理已退出。请重新打开后检测，或选择其他客户端。");
        return;
      }
      setClient(key);
      if (!key) { setGate(clients.length ? "检测到多个客户端，请选择一个。" : "请启动之前的客户端后重新检测，或手动选择 Clash Verge。"); return; }
      if (key!=="verge") {
        const {nodes} = await api<{nodes:Choice[]}>("clients/nodes",{client:key,...auth},signal);
        setNodes(nodes);
        setNode(!rebind && nodes.length===1 ? nodes[0].value : "");
        setGate("未找到可核验的具体节点，请更新客户端内核或检查当前配置。");
        return;
      }
      const result = await api<{subscriptions:Subscription[]}>("catalog",{},signal);
      const choices = result.subscriptions;
      setSubscriptions(choices);
      choose(choices.length === 1 ? choices[0] : undefined);
      setGate("未找到可用节点。请在 Clash Verge 中选中订阅并更新节点，然后重新检测。");
    } catch (e) { setGate((e as Error).message); }
    finally { setBusy(""); }
  }
  useEffect(() => {
    detect();
    return () => controller.abort();
  }, [controller]);
  useEffect(() => {
    if (!preview) return;
    previewTitle.current?.focus();
    const timer = window.setTimeout(() => {
      invalidate();
      setError("预检已过期，请再次发起部署。");
    }, 15 * 60 * 1000);
    return () => {
      clearTimeout(timer);
      api("preview/cancel", {ticket:preview.ticket}).catch(()=>{});
    };
  }, [preview]);

  useEffect(() => {
    if (!active || blocked || nameError) invalidate();
  }, [active,blocked,nameError]);

  async function prepare() {
    if (!probe.ready || busy || !active || preview) return;
    invalidate();
    setBusy("preview");
    try {
      const plan = await probe.prepare<Preview>(signal);
      if (signal.aborted || !plan) return;
      try {
        if (rebind && !plan.vm_maintenance) throw new Error("未确认原实例的维护计划，请重新预览。");
        if (vmAction(plan) === "maintenance") setPreview(plan);
        else await start(plan, false);
      } catch (e) {
        if (plan.ticket) api("preview/cancel", {ticket:plan.ticket}).catch(()=>{});
        throw e;
      }
    } catch(e) { setError((e as Error).message); }
    finally { setBusy(""); }
  }
  async function start(plan:Preview, maintenance:boolean) {
    setBusy("run");
    const result = await api<{env:string}>("run",{ticket:plan.ticket,maintenance},signal);
    if (signal.aborted) return;
    if (result.env !== name) throw new Error("部署目标已变化，请刷新后核对。");
    invalidate();
    rememberExit("vm/"+result.env, plan, "部署前实测");
    run(result.env,plan.ticket);
  }
  async function confirmPlan() {
    if (busy || !preview || !active || blocked || nameError) return;
    try { await start(preview, preview.requires_maintenance); }
    catch(e) { invalidate(); setError((e as Error).message); }
    finally { setBusy(""); }
  }
  return <div className={css.layout+" "+css.setup} hidden={!active}>
    <div className={css.editor} data-confirming={!!preview}>
    {env && <div className={css.setupBack}>
      {rebind && simulation && !busy && !preview && <Link className={css.link} to="/" state={{deployed:env}}><ArrowLeft/>返回 VM 首页</Link>}
      <button className={css.link} type="button" disabled={Boolean(busy)} onClick={()=>inspect(env)}>
        {!(rebind && simulation && !busy && !preview) && <ArrowLeft/>}返回部署进度
      </button>
    </div>}
    <header>
      <h1>{rebind ? "重新选择首跳" : env ? "继续部署 VM 环境" : "部署 Claude Code 环境"}{(env || simulation) && <small>{name}</small>}</h1>
      <p className={css.setupIntro}>{simulation ? "选择示例节点或首跳 VPS，再填入示例出口。" :
        rebind ? "请选择具体节点并重新填写落地。出口复测后确认维护，保留原磁盘和只读挂载，更新隧道并重新验收。" : "在独立虚拟机里运行，用内置的 Firefox 登录。"}
        {!simulation && !env && !names.length && !preview && <PracticeLink/>}
      </p>
    </header>
    <form id="configuration" ref={probe.form} method="post" autoComplete="off" spellCheck={false} onSubmit={e=>e.preventDefault()} onChange={edited}>
      <fieldset hidden={!!preview} disabled={Boolean(busy) || !active || blocked}>
        {!simulation && <input type="hidden" name="create" value={String(create)}/>}
        {env || simulation ? <input type="hidden" name="env" value={name}/> : <section className={css.card}>
          <Field name="env" label="环境名称" value={draft} required maxLength={32}
            aria-invalid={!!nameError} aria-describedby="vm-name-hint" onValueChange={value=>{setDraft(value);edited();}}/>
          <p id="vm-name-hint" role="status" className={nameError ? css.error : undefined}>{nameError || "使用小写字母、数字和短横线。部署后名称固定。"}</p>
        </section>}
        {rebind && <input type="hidden" name="rebind" value="true"/>}
        <FirstHop first={first} setFirst={setFirst} invalidate={edited} vmClient>
          {(rebind || clients.length > 0 || external || (!client && !busy)) && <Picker label="本机代理" name="proxy-app" value={client}
            placeholder="选择正在运行的客户端" options={[...clients,{value:"verge",label:"Clash Verge"}]}
            onSelect={value=>detect(value)}/>}
          {external && <>
            <input type="hidden" name="client" value={client}/>
            <p className={simulation ? undefined : css.gate}>{simulation ? "已模拟授权，仅显示示例节点。" : "仅支持公网 IPv4 的 TCP 落地。首次测量将下载并校验 Mac 检测工具。"}</p>
            {nodes.length > 0 && <Picker label="首跳节点" name="node" value={node} searchable
              placeholder="搜索或选择节点" options={nodes} onSelect={value=>{edited(); setNode(value);}}/>}
            {!simulation && <details key={client} open={!nodes.length}>
              <summary>授权读取本机代理</summary>
              <p>在{client==="party" ? " Clash Party " : " FlClash 的常规设置"}中启用外部控制器，使用规则模式，关闭局域网访问。
                只允许本机回环监听，并设置独立密钥。授权后密钥只保存在本机用户专属目录，供启动和诊断复查。</p>
              {client==="party" ? <Picker name="controller-choice" label="控制器地址" value={port}
                options={["9090","9091"].map(value=>({value,label:"127.0.0.1:"+value}))}
                onSelect={setPort}/> : <p>控制器地址为 127.0.0.1:9090</p>}
              <div className={css.field}>
                <label htmlFor="controller-key">外部控制器密钥</label>
                <GlassInput id="controller-key" className={css.input} optics={fieldOptics} size="lg" clearLabel="清空控制器密钥"
                  controller={secret} type="password" autoComplete="new-password" maxLength={1024}/>
              </div>
              <button type="button" className={css.link} onClick={()=>detect(client,true)}>授权并读取节点</button>
            </details>}
            {probe.missingRule==="" && <p className={css.gate}>无法从文件中唯一识别规则地址，请改用手动填写或粘贴链接。</p>}
            {!simulation && probe.missingRule && nodeName && <div className={css.gate}>
              <p>请将下面的规则加到当前配置的 rules 列表首行。它会影响这台 Mac 上访问该地址的所有连接，请先确认没有其他环境使用不同首跳。</p>
              <code style={{overflowWrap:"anywhere",userSelect:"all"}}>{rule}</code>
              <button type="button" className={css.link} onClick={async()=>{
                try { await navigator.clipboard.writeText(rule); setCopied(true); }
                catch { setError("请选中上方规则手动复制。"); }
              }}>{copied ? "已复制" : "复制规则"}</button>
              <p>保存并重载客户端配置后，刷新节点并重新选择。控制台会自动复检。</p>
            </div>}
          </>}
          {!count && <p role="status" className={css.gate}>{gate}
            {!simulation && !busy && !rebind && client==="verge" && " 也可切换到「首跳 VPS」。"}
          </p>}
          {!external && subscriptions.length > 0 && <>
            {subscriptions.length > 1 && <Picker label="订阅来源" name="subscription" value={subscription} placeholder="搜索或选择订阅来源" searchable
              options={subscriptions.map(item => ({value:item.id, label:item.label}))}
              onSelect={value => { edited(); choose(subscriptions.find(s => s.id === value)); }} />}
            <NodePicker source={subscriptions.find(item=>item.id===subscription)} multiple={subscriptions.length>1} node={node}
              onSelect={value => { edited(); setNode(value); }} />
          </>}
          <div className={css.sources}>
            <button id="detect" aria-busy={busy === "detect"} type="button" className={css.link} onClick={()=>detect(client)}><RefreshCw />{busy === "detect" ? "检测中…" : count ? "刷新节点" : "重新检测"}</button>
          </div>
        </FirstHop>
        {simulation ? <ExampleLanding server={server} first={first} setServer={setServer} setFirst={setFirst} invalidate={edited}/>
          : <Landing onServer={setServer} invalidate={edited}/>}
      </fieldset>
    </form>
      {error && !preview && <p role="alert" className="incident">{error}</p>}
      {preview && <section className={css.card} id="preview">
        <h2 tabIndex={-1} ref={previewTitle}>部署需要维护网络</h2>
        {preview.requires_maintenance && <div className={css.maintenance} data-required="true">
          {preview.host_maintenance && <p>将更改共享 Clash 配置，可能中断这台 Mac 和其他 VM 的代理连接。</p>}
          {preview.vm_maintenance && <p>将调整已有 VM 的连接，可能短暂中断。</p>}
        </div>}
        <details open={!preview.requires_maintenance}>
          <summary>部署内容与端口</summary><p className={css.summary}>{preview.summary}</p>
          {preview.mounts.length > 0 && <ol id="mount-list">{preview.mounts.map(path=><li key={path}><code>{path}</code></li>)}</ol>}
        </details>
        {error && <p role="alert" className={css.error}>{error}</p>}
        <div className={css.buttons}>
          <GlassButton tint={.82} type="button" className="quiet" disabled={Boolean(busy)} onClick={()=>{
            invalidate();
            requestAnimationFrame(()=>document.getElementById("deploy")?.focus());
          }}>返回修改</GlassButton>
          <GlassButton material="tinted" id="start" className={css.primary} disabled={Boolean(busy)} onClick={confirmPlan}>
            {busy === "run" ? "正在提交…" : preview.requires_maintenance ? "维护网络并部署" : "开始部署"}<ChevronRight />
          </GlassButton>
        </div>
      </section>}
    </div>
    <RouteSummary probe={probe} prompt={routePrompt(selected,server,probe.invalid)} result={preview} disabled={!!busy || !active || blocked || !!nameError}/>
    {!preview && <DeployAction probe={probe} disabled={!!busy || !active || blocked || !!nameError} onDeploy={prepare}
      hint={blocked ? "请等待其他部署完成，或刷新环境状态。" : nameError ? "请先修改环境名称。" :
        !selected ? "请先选择首跳节点，或填写首跳 VPS。" : !server ? "填好出口 VPS 后会自动检测出口。" :
        probe.invalid ? probe.invalid : probe.failure ? "请核对配置，在公网出口处重新检测。" : !probe.ready ? "出口检测通过后即可继续。" :
        simulation ? rebind ? "先预览维护影响，确认后开始模拟部署。" : "模拟部署约需 20 秒，可逐步查看进度。" : rebind ? "先查看网络变更，确认后再执行。" :
        "将复核公网出口和时区。如需维护网络，会先请你确认。"}
      submitting={busy==="preview" || busy==="run"}
      text={busy === "preview" ? "正在复核出口…" : busy === "run" ? "正在提交…" : rebind ? "预览网络维护" : env ? "继续部署" : "一键部署 VM 环境"} />}
  </div>;
}

export function TaskProgress({state, steps=[], step, message, stale=false}: {
  state:DeploymentState; steps?:Progress["steps"]; step?:string; message?:string; stale?:boolean;
}) {
  const active = steps.find(s=>s.state === state && ["running","failed","action_required"].includes(state));
  // A new run may be visible before its first progress record has replaced the previous one.
  const rows = state==="running" && !active ? [] : steps;
  const finished = rows.filter(s=>s.state==="complete" || s.state==="skipped").length;
  const title = active?.label || step || (state==="running" ? "等待部署进度" : stages[state]);
  const detail = message || active?.message;
  return <div className={css.tracking} data-stale={stale}>
    <div className={css.live} data-phase={state}>
      <div role="status" aria-atomic="true">
        <strong>{stale ? "进度更新中断" : stages[state]}</strong>
        <h2 key={title}>{title}</h2>
        {detail && <p>{detail}</p>}
      </div>
      {rows.length>=6 && <div className={css.flight}>
        <Globe illustration progress={finished/rows.length}/>
      </div>}
      {rows.length > 0 && <div className={css.meter}>
        <div><b><GlassCounter value={finished} locales="zh-CN" follow/></b> / {rows.length} 项已处理</div>
        <div className={css.track} role="progressbar" aria-label="本次部署进度"
          aria-valuenow={finished} aria-valuemin={0} aria-valuemax={rows.length}>
          {rows.map(s=><span key={s.id} data-phase={s.state}/>)}
        </div>
      </div>}
    </div>
    {rows.length > 0 && <ol className={css.steps} aria-label="本次部署任务">
      {rows.map((s,i)=>{
        const Icon = s.state==="complete" ? Check : s.state==="running" ? LoaderCircle :
          s.state==="failed" ? CircleAlert : s.state==="action_required" ? CirclePause : null;
        return <li key={s.id} data-phase={s.state} aria-current={s===active ? "step" : undefined}>
          <span aria-hidden="true">{Icon ? <Icon/> : i+1}</span>
          <div><strong>{s.label}</strong>
            {s!==active && s.state!=="complete" && s.message && s.message!=="已通过。" && <p>{s.message}</p>}</div>
          <span>{stale && s===active ? "上次进度" : stages[s.state]}</span>
        </li>;
      })}
    </ol>}
  </div>;
}

type VMProgress = Progress & {readAt:string};

function revealStop(element:HTMLDetailsElement | null) {
  if (element) element.open = true;
}

function StepDetails({step, stale}: {step:Step; stale:boolean}) {
  const {message, state} = step;
  const text = message && message!=="已通过。" ? message : stages[state];
  const lines = step.id==="apps" || step.id==="verify" ? text.split("\n") : [text];
  return <>{lines.map((line,index)=>{
    const last = index===lines.length-1;
    const separator = lines.length>1 ? line.indexOf(" · ") : -1;
    const label = lines.length===1 ? step.label : last && (state==="failed" || state==="action_required") ? "停止原因" :
      last && state==="running" ? stale ? "上次动作" : "当前动作" : step.label;
    return <li key={index}>
      <span>{separator>0 ? line.slice(0,separator) : label}</span>
      <small data-state={last && !stale && !processed(step) ? state : undefined}>
        {separator>0 ? line.slice(separator+3) : line}
      </small>
    </li>;
  })}</>;
}

function DeploymentProgress({status, stale, children}: {status:VMProgress; stale:boolean; children:ReactNode}) {
  const {state, steps} = status;
  const progress = vmProgress(status, stale);
  if (!progress) return <div className={css.card}>
    <strong role="status">{stale ? "进度更新中断" : state==="running" ? "等待读取本次部署进度" : stages[state]}</strong>
    {children}
  </div>;
  const {running,stopped,active,current,count,playing,detail} = progress;
  return <div className={vm.progress}>
    <section className={css.card+" "+vm.live} data-playing={playing}>
      <div role="status" aria-atomic="true">
        <small>{stale ? "进度更新中断 · 上次进度" : current>=0 ? `第 ${current+1} / 4 阶段 · ${stages[state]}` : stages[state]}</small>
        <h2>{current>=0 ? vmPhases[current].name : state==="complete" ? "部署完成" : "等待部署"}</h2>
        {detail && <p key={active?.id} data-state={stale ? undefined : state}>{detail}</p>}
      </div>
      {(current>=0 || state==="complete") && <VMAssembly phase={current>=0 ? current : 3} playing={playing}/>}
      <div className={vm.counter}><b><GlassCounter value={count} locales="zh-CN" follow/></b> / {steps.length} 项已处理</div>
      <div className={vm.meter} role="progressbar" aria-label="本次部署进度" aria-valuenow={count}
        aria-valuemin={0} aria-valuemax={steps.length}>
        {steps.map(step=><span key={step.id} data-phase={step.state}/>)}
      </div>
      {running && <p>最近读取于 {status.readAt}。{stale ? "正在重新连接。" : "按处理项计数，不估算剩余时间。"}</p>}
      {stopped && !stale && !status.retry && !status.rebind_error && <p>{count>=2 && "前面的网络改动可能已经生效。"}继续部署会重新预检，验收通过后才能启动 Claude Code。</p>}
      {state==="complete" && <p>这是上次部署的验收结果。启动前仍会重新核验。</p>}
      {children}
    </section>
    <section className={css.card+" "+vm.phases} aria-label="部署阶段">
      {vmPhases.map(({name,ids},index)=>{
        const rows = steps.filter(step=>ids.includes(step.id));
        const done = rows.length===ids.length && rows.every(processed);
        const selected = index===current;
        const phase = done ? "complete" : selected ? state : "pending";
        return <details key={name} ref={selected && stopped ? revealStop : undefined}
          open={selected || (state==="complete" && index===3)}
          aria-current={selected ? "step" : undefined}>
          <summary>
            <span className={vm.number} data-state={phase} aria-hidden="true">{done ? <Check/> : index+1}</span>
            <strong>{name}</strong>
            <small data-state={stale && selected ? undefined : phase}>
              {selected && playing && <LoaderCircle className={css.spinner}/>}
              {stale && selected ? "上次进度" : stages[phase]}
            </small>
            <ChevronRight aria-hidden="true"/>
          </summary>
          <ul>{rows.map(step=><StepDetails key={step.id} step={step} stale={stale}/>)}</ul>
        </details>;
      })}
    </section>
  </div>;
}

function Workflow({env,followOnOpen,...options}: VMOptions & {env: string; followOnOpen:boolean}) {
  const navigate = useNavigate();
  const {key, state} = useLocation();
  const [status,setStatus] = useState<VMProgress>();
  const [error,setError] = useState("");
  const [editing,setEditing] = useState(!env);
  const [initialized,setInitialized] = useState(!env);
  const [rebind,setRebind] = useState(false);
  const ticket = simulation ? undefined : state?.ticket;
  const [revision,setRevision] = useState(0);
  const [refreshing,setRefreshing] = useState(false);
  const follow = useRef(followOnOpen || Boolean(env && state?.follow === env));
  const fromHome = useRef(Boolean(env && state?.rebind===env));
  function edit(existing:boolean) {
    setRebind(existing);
    setInitialized(true);
    setEditing(true);
    window.scrollTo(0,0);
  }
  useEffect(() => {
    if (!env || editing) return;
    const controller = new AbortController();
    const {signal} = controller;
    let timer: number;
    setRefreshing(true);
    async function load() {
      try {
        const next = await api<Progress>("status",vmStatusRequest(env,ticket),signal);
        if (signal.aborted) return;
        if (next.env !== env) throw new Error("无法确认当前 VM 的进度，请刷新重试。");
        setStatus({...next,readAt:new Date().toLocaleTimeString("zh-CN",{hour12:false})});
        setError("");
        const requested = fromHome.current;
        fromHome.current = false;
        if (requested && canRebind(next) && !options.blocked) {
          edit(true);
        } else if (next.state === "running") {
          follow.current = true;
          timer = window.setTimeout(load,1400);
        } else if (next.state === "complete" && next.deployed && follow.current) {
          follow.current = false;
          navigate("/",{replace:true,state:{deployed:env}});
        } else {
          follow.current = false;
        }
      } catch(e) {
        if (signal.aborted) return;
        setError((e as Error).message);
        if (follow.current) timer = window.setTimeout(load,2500);
      } finally {
        if (!signal.aborted) setRefreshing(false);
      }
    }
    load();
    return () => {controller.abort(); clearTimeout(timer);};
  },[env,ticket,revision,navigate,editing]);

  function openProgress(name: string, started: boolean, nextTicket = ticket) {
    setEditing(false);
    setStatus(undefined);
    setError("");
    follow.current = started;
    const draft = !env ? {fromCreate:name, formKey:key}
      : state?.fromCreate === env ? {fromCreate:env, formKey:state.formKey} : {};
    navigate("/deploy/"+name,{replace:true,state:{...draft,ticket:nextTicket,follow:started ? name : ""}});
    window.scrollTo(0,0);
  }
  const retry = status && vmRetry(status);
  return <main className={"wrap "+css.focusPage}>
    {!editing && <div className="page-head">
      <div><h1>部署进度<small>{env}</small></h1>
        {status?.state==="running" && !error && !status.record_error && <p className="health">
          {simulation ? "正在模拟部署。刷新或关闭标签页会清空本次演练。" : "部署在后台进行，关闭页面后可回来查看。"}
        </p>}
      </div>
      {env && <GlassButton tint={.82} id="refresh" className="quiet" disabled={refreshing} aria-busy={refreshing}
        onClick={()=>setRevision(r=>r+1)}><RefreshCw />{refreshing ? "正在刷新…" : "刷新进度"}</GlassButton>}
    </div>}
    {error && <p role="alert" className="incident">{error}</p>}
    {env && !editing && <section id="progress">
      {(status?.rebind_error || status?.error) && <p role="alert" className="incident">{status.rebind_error || status.error}</p>}
      {status?.state==="idle" ? <div className={css.card}>
        <p>没有可继续的部署记录。请返回 VM 环境查看已有实例，或另名新建。</p>
        <Link className={css.link} to="/" state={{choose:true}}>返回 VM 环境<ChevronRight/></Link>
      </div> : status ? <DeploymentProgress status={status} stale={!!error}>
        {status.retry!=="home" && status.deployed && status.state!=="running" && !status.control_blocked && <Link className={css.link} to="/" state={{deployed:env}}>查看 VM 状态<ChevronRight /></Link>}
        {status.retry==="home" && <Link className={css.link} to="/" state={{choose:true}}>返回 VM 环境核对最新记录<ChevronRight/></Link>}
        {!options.blocked && retry && <GlassButton material="tinted" id="retry" className={css.primary} disabled={refreshing || !!error} onClick={() => {
          edit(retry==="rebind");
        }}>{retry==="rebind" ? "重新选择首跳" : retry==="create" ? "重试新建" : "继续部署"}<ArrowRight/></GlassButton>}
      </DeploymentProgress> :
        !error && <p role="status"><LoaderCircle className={css.spinner}/> 正在读取部署进度…</p>}
    </section>}
    {initialized && <Configuration {...options} key={String(rebind)} env={env} rebind={rebind} active={editing} create={!env || retry==="create"} run={(name,ticket) => openProgress(name,true,ticket)} inspect={name => openProgress(name,false)} />}
  </main>;
}

export default function Deployment({env = "",follow = false,...options}: VMOptions & {env?: string;follow?:boolean}) {
  // Only reuse the draft when this tab advances from creation to its own progress.
  const { key, state } = useLocation();
  const formKey = env && state?.fromCreate !== env ? "instance-"+env : "draft-"+(state?.formKey || key);
  return <Workflow {...options} key={formKey} env={env} followOnOpen={follow} />;
}
