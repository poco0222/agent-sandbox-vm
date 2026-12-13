import {GlassButton} from "./liquid-glass/glass-button";
import {createInputController} from "@ui-sdk/react/input";
import { useEffect, useRef, useState, type FormEvent, type ReactNode } from "react";
import { Link, useLocation, useNavigate } from "react-router";
import { ArrowRight, Box, Check, ChevronRight, CircleAlert, CirclePause, Globe2, Link2, LoaderCircle, Monitor, RefreshCw, Server, Waypoints } from "lucide-react";
import { api, stages, type DeploymentState, type Progress } from "./api";
import { useExitProbe, type Exit, type ExitProbe } from "./useExitProbe";
import { formatEgressRegion } from "./panel.js";
import { vmAction } from "./request";
import Picker from "./Picker";
import { parseLandingInput } from "./landing";
import {action} from "./Glass";
import {GlassLayer, GlassSwap} from "./liquid-glass/glass-layer";
import {GlassTabs} from "./liquid-glass/glass-tabs";
import {GlassInput, type GlassInputProps} from "./liquid-glass/glass-input";
import {GlassCounter} from "./liquid-glass/glass-counter";
import {Checkbox} from "./liquid-glass/controls/Checkbox";
import {GlassLens} from "./liquid-glass/glass-lens";
import Globe from "./Globe.jsx";
import css from "./Console.module.css";

export interface Subscription { id: string; label: string; nodes: string[] }
interface Preview extends Exit {
  ticket: string; summary: string; requires_maintenance: boolean; landing_server: string;
  host_maintenance: boolean; vm_maintenance: boolean; mounts: string[]; host_port: number;
  ports: { SSH_LOCAL_PORT: number; ORCA_PORT: number; BROWSER_VNC_PORT: number };
}

const protocols = [
  {value:"socks5", label:"SOCKS5"}, {value:"http", label:"HTTP"},
  {value:"wireguard", label:"WireGuard"}, {value:"hysteria2", label:"Hysteria2"},
  {value:"ss", label:"Shadowsocks"}, {value:"trojan", label:"Trojan"},
  {value:"vless", label:"VLESS"}, {value:"vmess", label:"VMess"},
];
const ciphers = ["aes-128-gcm","aes-256-gcm","chacha20-ietf-poly1305","2022-blake3-aes-128-gcm","2022-blake3-aes-256-gcm"]
  .map(value => ({value, label:value}));

const fieldOptics = {shadow:.42, shadowSoftness:1.35, shadowOffset:.7, saturation:1.2};
// The canvas checkbox expects a resolved CSS color, not a var() expression.
const checkboxColor = getComputedStyle(document.documentElement).getPropertyValue("--accent").trim();

function Field({label, name, ...props}: GlassInputProps & {label:string; name:string}) {
  return <div className={css.field}>
    <label htmlFor={name}>{label}</label>
    <GlassInput {...props} className={css.input} optics={fieldOptics} size="lg" id={name} name={name} clearLabel={"清空"+label}/>
  </div>;
}

function exitRegion(meta:Exit["meta"]) {
  const country = meta?.country && /^[A-Z]{2}$/.test(meta.country)
    ? new Intl.DisplayNames(["zh-CN"], {type:"region"}).of(meta.country) : meta?.country;
  return formatEgressRegion({...meta, country});
}

export function RouteSummary({host=false, saved=false, name, node, server, custom=false, waiting=false, probe, result}: {
  host?:boolean; saved?:boolean; name:string; node:string; server:string; custom?:boolean; waiting?:boolean;
  probe:ExitProbe; result?:Partial<Exit>;
}) {
  const exit = result?.egress_ip ? result : probe.failure ? undefined : probe.result;
  const current = saved || result ? 0 : probe.step;
  const meta = exit?.meta;
  const region = exitRegion(meta);
  const status = saved ? "沿用原出口" : probe.checking ? "正在检测…" : probe.failure ? "请重新检测" :
    !node ? (custom ? "待填写首跳" : "待选择首跳") : current===1 ? "待配置落地" :
    server ? "待补全配置" : "填入 VPS 后自动检测";
  const rows = [
    {label:host ? "主机入口" : "虚拟机", icon:host ? Monitor : Box, value:name},
    ...saved ? [] : [
      {label:custom ? "首跳 VPS" : "首跳节点", icon:Waypoints, value:node, hint:custom ? "待填写" : waiting ? "待检测订阅" : "待选择"},
      {label:"落地 VPS", icon:Server, value:server, hint:"待填写"},
    ],
  ];
  return <aside className={css.route} aria-label="部署路径">
    <div className={css.destination}><Globe meta={meta} historical={false} illustration /></div>
    <ol>{rows.map(({label,icon:Icon,value,hint},index)=>
      <li key={label} data-filled={!!value} data-active={index>0 && index===current}>
        <span className={css.station}><Icon aria-hidden="true"/></span>
        <span>{label}</span><strong>{value || hint}</strong>
      </li>)}</ol>
    <div className={css.outlet} role={current===3 ? undefined : "status"} data-active={current===3}
      data-phase={probe.failure ? "failed" : probe.checking ? "checking" : exit ? "measured" : "idle"}>
      {probe.checking ? <LoaderCircle className={css.spinner}/> : probe.failure ? <CircleAlert/> : exit ? <Check/> : <Globe2/>}
      <span>公网出口</span>
      <strong>{current===3 && exit ? "已测得，请核对" : exit?.egress_ip || status}</strong>
      {current!==3 && (region || exit?.timezone) && <span>{[region,exit?.timezone].filter(Boolean).join(" · ")}</span>}
    </div>
  </aside>;
}

const stepNames = ["选择首跳", "配置落地", "确认出口", "部署环境"];

export function StepBar({current, back}: {current:number; back?:(step:number)=>void}) {
  const bar = useRef<HTMLOListElement>(null);
  const previous = useRef(current);
  useEffect(()=>{
    if (previous.current !== current) bar.current?.querySelector<HTMLElement>('[aria-current]')?.focus();
    previous.current = current;
  },[current]);
  return <div className={css.stepRail}><ol className={css.stepBar} ref={bar} aria-label="部署步骤">
    {stepNames.map((name,index)=>{
      const step = index + 1;
      const done = step < current;
      const content = <><span aria-hidden="true">{done ? <Check/> : step}</span>{name}</>;
      return <li key={name} data-done={done} aria-current={step === current ? "step" : undefined} tabIndex={step === current ? -1 : undefined}>
        {step===current && <i data-glass-highlight="" aria-hidden="true"/>}
        {done && back ? <button type="button" aria-label={"返回"+name} onClick={()=>back(step)}>{content}</button> : content}
      </li>;
    })}
  </ol><GlassLens value={current}/></div>;
}

export function SetupFields({probe, onServer, children}: {
  probe:ExitProbe; onServer:(text:string)=>void; children:ReactNode;
}) {
  const {step, result, checking, failure} = probe;
  return <div className={css.panes} data-back={probe.back}>
    <div hidden={step!==1}>{children}</div>
    <fieldset hidden={step!==2} disabled={step===1}>
      <Landing onServer={onServer} invalidate={probe.refresh}/>
    </fieldset>
    {step===3 && <section className={css.card} aria-live="polite">
      <div className={css.heading}>
        <h2>{checking ? "正在检测公网出口…" : failure ? "请重新检测出口" : "确认公网出口"}</h2>
        {result && !failure && <button type="button" className={css.link} onClick={probe.refresh}><RefreshCw/>重新检测出口</button>}
      </div>
      {failure ? <p className={css.error} role="alert">{failure}</p> : result ? <>
        <dl className={css.exitFacts}>
          <dt>公网 IP</dt><dd>{result.egress_ip}</dd>
          <dt>所在地</dt><dd>{exitRegion(result.meta) || "未获取"}</dd>
          <dt>时区</dt><dd>{result.timezone}</dd>
        </dl>
        <p>请核对出口所在地和时区。若与预期不符，可返回修改节点。</p>
      </> : <p>正在通过首跳和落地 VPS 查询出口地址和时区。</p>}
    </section>}
  </div>;
}

export function DeployAction({host=false, disabled, submitting, text, hint, probe, server}: {
  host?:boolean; disabled:boolean; submitting:boolean; text:string; hint:string; probe?:ExitProbe; server:string;
}) {
  const step = probe?.step ?? 3;
  const blocked = disabled || (step===2 && !server) || (step>=3 && !!probe && !probe.ready);
  const pending = step===3 && (submitting || !!probe?.checking);
  const liquid = (!blocked || pending) && <GlassLayer material="clear" tint={.84} optics={action}
    droplet={pending ? "merged" : "apart"}/>;
  return <div className={css.routeActions}>
    <div>
    {probe && step>1 && <GlassButton className={css.back} tint={.86} disabled={disabled}
      onClick={()=>probe.setStep(step-1)}>上一步</GlassButton>}
    {probe && step < 3 ?
      <button data-glass-host="" key="advance" type="button" disabled={blocked}
        onClick={()=>{ if (probe.form.current?.reportValidity()) probe.setStep(step+1); }}>
        {liquid}<GlassSwap>{step===1 ? "配置落地 VPS" : "确认公网出口"}</GlassSwap>
        <span data-glass-drop="" aria-hidden="true"><ArrowRight/></span>
      </button> : probe?.failure ?
      <GlassButton material="tinted" disabled={disabled} onClick={probe.refresh}><RefreshCw/>重新检测出口</GlassButton>
    :
      <button id={host ? "host-deploy" : "deploy"} form={host ? "host-form" : "configuration"}
        type="submit" data-glass-host="" disabled={blocked} aria-busy={pending}>
        {liquid}
        <GlassSwap>{probe?.checking ? "正在检测出口…" : text}</GlassSwap>
        <span data-glass-drop="" aria-hidden="true">
          {pending ? <LoaderCircle className={css.spinner}/> : <ArrowRight/>}
        </span>
      </button>
    }
    </div>
    <p>{step===1 ? "首跳负责连接落地 VPS，最终出口由落地 VPS 决定。" :
      step===2 ? "填好后自动通过两跳网络向 IPinfo 查询出口和时区。" : probe?.failure ? "可以重试，或返回上一步修改连接。" : hint}</p>
  </div>;
}

export function FirstHop({first, setFirst, invalidate, children}: {
  first:string|null; setFirst:(value:string|null)=>void; invalidate:()=>void; children:ReactNode;
}) {
  const custom = first !== null;
  return <section className={css.card}>
    <div className={css.heading}>
      <h2>首跳来源</h2>
      <GlassTabs className="segmented" aria-label="首跳来源" value={custom ? "vps" : "subscription"}
        options={[{value:"subscription",label:"Clash 订阅"},{value:"vps",label:"首跳 VPS"}]}
        onValueChange={next=>{
          if (custom === (next==="vps")) return;
          invalidate();
          setFirst(next==="vps" ? "" : null);
        }}/>
    </div>
    {custom ? <Landing first invalidate={invalidate} onServer={setFirst}/> : children}
  </section>;
}

export function Landing({first=false, onServer, invalidate}: {
  first?:boolean; onServer:(text:string)=>void; invalidate:()=>void;
}) {
  const field = (name:string) => first ? "first-"+name : name;
  const id = first ? "first" : "landing";
  const title = first ? "首跳 VPS" : "落地 VPS";
  const Container = first ? "div" : "section";
  const [mode,setMode] = useState("粘贴解析");
  const [feedback,setFeedback] = useState("");
  const [link] = useState(createInputController);
  function parse(input:HTMLInputElement, text:string) {
    try {
      const node = text ? parseLandingInput(text) : null;
      const summary = node ? node.type.toUpperCase() + (node.tls ? " + TLS" : "") + " · " + node.server + ":" + node.port : "";
      onServer(summary);
      setFeedback(summary ? "已识别 " + summary : "");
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
  const [vision,setVision] = useState(true);
  const basic = ["socks5","http"].includes(protocol);
  const uuid = ["vless","vmess"].includes(protocol);
  return <Container className={first ? css.firstFields : css.card} role="group" aria-label={title}>
    <div className={css.heading}>
      {first ? <span>接入节点</span> : <h2>连接落地 VPS</h2>}
      <GlassTabs className="segmented" aria-label={title+"配置方式"} value={mode}
        options={["粘贴解析","手动填写","导入文件"].map(label=>({value:label,label}))}
        onValueChange={next=>{
          if (mode===next) return;
          invalidate();
          setMode(next);
          setFeedback("");
          onServer("");
        }}/>
    </div>
    {mode==="粘贴解析" ? <>
      <GlassInput controller={link} className={css.paste} start={<Link2 aria-hidden="true"/>} optics={fieldOptics} size="lg" clearLabel={"清空"+title+"链接"}
        aria-label={title+" 节点链接"} key="link" type="password" id={id+"-link"} name={id+"-link"} required
        autoComplete="new-password" placeholder={"粘贴"+title+" 分享链接，自动识别节点"}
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
        {feedback || (first ? "使用已开通代理服务的 VPS，部署时沿用 Clash 当前配置。" : "支持 Mixed（SOCKS5 / HTTP）、VLESS、Trojan、WireGuard、Hysteria2、SS 和 VMess。")}
      </p>
    </> : mode==="手动填写" ? <div className={css.fields}>
      <Picker label="代理协议" name={field("protocol")} value={protocol} options={protocols}
        onSelect={value => { invalidate(); setProtocol(value); }} />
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
      {(basic || uuid) && <div className={css.option}><Checkbox name={field("tls")} label="启用 TLS" checked={tls} color={checkboxColor} onChange={value=>{invalidate();setTls(value);}}/></div>}
      {protocol==="vless" && tls && <details><summary>Reality / XTLS</summary>
        <Field label="Reality 公钥" name={field("pbk")} /><Field label="Short ID" name={field("sid")} />
        <div className={css.option}><Checkbox name={field("vision")} label="XTLS Vision" checked={vision} color={checkboxColor} onChange={value=>{invalidate();setVision(value);}}/></div>
      </details>}
      {(protocol === "trojan" || protocol==="hysteria2" || (tls && (basic || uuid))) &&
        <Field label="服务器名称（SNI，可选）" name={field("sni")} maxLength={253} />}
    </div> : <>
      <label>选择单节点配置<input type="file" id={id+"-file"} name={id+"-file"} required accept=".json,.yaml,.yml,.conf"
        onChange={e=>onServer(e.target.files?.length ? "已选择配置文件" : "")}/></label>
      <p>支持 Mihomo 单节点 JSON、YAML 或 WireGuard 单对端 .conf，最多 48 KB。</p>
    </>}
  </Container>;
}

function Configuration({env, active, run, inspect}: {
  env: string; active: boolean; run: (name:string) => void; inspect: (name:string) => void;
}) {
  const [controller] = useState(() => new AbortController());
  const {signal} = controller;
  const name = env || "sandbox";
  const [server,setServer] = useState("");
  const [subscriptions,setSubscriptions] = useState<Subscription[]>([]);
  const [subscription,setSubscription] = useState("");
  const [node,setNode] = useState("");
  const [first,setFirst] = useState<string|null>(null);
  const selected = first ?? node;
  const probe = useExitProbe(active ? selected : "");
  const [source,setSource] = useState("");
  const [gate,setGate] = useState("");
  const [busy,setBusy] = useState("");
  const [preview,setPreview] = useState<Preview>();
  const [error,setError] = useState("");
  const previewTitle = useRef<HTMLHeadingElement>(null);
  const nodes = subscriptions.find(item=>item.id===subscription)?.nodes ?? [];
  const count = subscriptions.reduce((total,item)=>total+item.nodes.length,0);
  function invalidate() {
    setPreview(undefined);
    setError("");
  }
  function edited() {
    invalidate();
    probe.refresh();
  }
  function choose(item?: Subscription) {
    setSubscription(item?.id ?? "");
    setNode(item?.nodes.length === 1 ? item.nodes[0] : "");
  }
  async function detect() {
    invalidate();
    setBusy("detect");
    setSubscriptions([]);
    choose();
    setGate("正在检测本机已有订阅…");
    try {
      const result = await api<{subscriptions:Subscription[]}>("catalog",source.trim() ? {subscription_file:source.trim()} : {},signal);
      const choices = result.subscriptions;
      setSubscriptions(choices);
      choose(choices.length === 1 ? choices[0] : undefined);
      setGate("未找到订阅节点。可填写首跳 VPS，或指定已有订阅文件后重新检测。");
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
    if (!active) invalidate();
  }, [active]);

  async function prepare(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!probe.ready || busy || !active || preview) return;
    invalidate();
    setBusy("preview");
    try {
      const plan = await probe.prepare<Preview>(signal);
      if (signal.aborted || !plan) return;
      try {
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
    invalidate();
    run(result.env);
  }
  async function confirmPlan() {
    if (busy || !preview || !active) return;
    try { await start(preview, preview.requires_maintenance); }
    catch(e) { invalidate(); setError((e as Error).message); }
    finally { setBusy(""); }
  }
  return <div className={css.layout+" "+css.setup} hidden={!active}>
    <div className={css.editor}>
    <header>
      <h1>{env ? "继续初始化" : "部署 VM 环境"}{env && <small>{env}</small>}</h1>
      <p>在独立虚拟机中运行 Firefox、Claude Code 和 Orca，使用两跳网络。</p>
    </header>
    <StepBar current={preview || busy==="run" ? 4 : probe.step} back={busy || preview ? undefined : step=>{invalidate();probe.setStep(step);}}/>
    <form id="configuration" ref={probe.form} method="post" autoComplete="off" spellCheck={false} onSubmit={prepare} onChange={edited}>
      <fieldset hidden={!!preview} disabled={Boolean(busy) || !active}>
        <input type="hidden" name="env" value={name} />
        <SetupFields probe={probe} onServer={setServer}>
        <FirstHop first={first} setFirst={setFirst} invalidate={edited}>
          {!count && <p role="status" className={css.gate}>{gate}</p>}
          {count > 0 && <div className={css.fields}>
            <Picker label="订阅来源" name="subscription" value={subscription} placeholder="选择订阅来源" searchable
              options={subscriptions.map(item => ({value:item.id, label:item.label}))}
              onSelect={value => { edited(); choose(subscriptions.find(s => s.id === value)); }} />
            <Picker label="首跳节点" name="node" value={node} placeholder="选择首跳节点" searchable disabled={!nodes.length}
              options={nodes.map(value => ({value, label:value}))}
              onSelect={value => { invalidate(); setNode(value); }} />
          </div>}
          <div className={css.sources}>
          <details><summary>使用已有订阅文件</summary>
            <Field label="订阅文件绝对路径" name="source-file" placeholder="/path/to/subscription.yaml" maxLength={4096}
              value={source} onValueChange={next => {
                setSource(next); setSubscriptions([]); choose(); setGate("订阅文件已更改，请重新检测。");
              }} onKeyDown={e => {if (e.key==="Enter") {e.preventDefault(); detect();}}} />
          </details>
            <button id="detect" aria-busy={busy === "detect"} type="button" className={css.link} onClick={detect}><RefreshCw />{busy === "detect" ? "检测中…" : "重新检测"}</button>
          </div>
        </FirstHop>
        </SetupFields>
      </fieldset>
    </form>
    {!preview && <DeployAction probe={probe} server={server} disabled={!selected || Boolean(busy) || !active}
      submitting={busy==="preview" || busy==="run"}
      text={busy === "preview" ? "正在复核出口…" : busy === "run" ? "正在提交…" : env ? "继续部署" : "一键部署 VM 环境"}
      hint="部署前会再次核对出口 IP 和时区。" />}
      {env && <button className={css.link} type="button" disabled={Boolean(busy)} onClick={()=>inspect(env)}>返回部署进度</button>}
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
    <RouteSummary probe={probe} name={name} node={selected} custom={first !== null} waiting={!count} server={preview?.landing_server || server} result={preview}/>
  </div>;
}

export function TaskProgress({state, steps=[], step, message, stale=false}: {
  state:DeploymentState; steps?:Progress["steps"]; step?:string; message?:string; stale?:boolean;
}) {
  const active = steps.find(s=>s.state === state && ["running","failed","action_required"].includes(state));
  // A new run may be visible before its first progress record has replaced the previous one.
  const rows = state==="running" && !active ? [] : steps;
  const finished = rows.filter(s=>s.state==="complete" || s.state==="skipped").length;
  const title = active?.label || step || (state==="running" ? "等待部署进度" : "初始化 VM");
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
            {s!==active && s.message && s.message!=="已通过。" && <p>{s.message}</p>}</div>
          <span>{stale && s===active ? "上次进度" : stages[s.state]}</span>
        </li>;
      })}
    </ol>}
  </div>;
}

function Workflow({env,followOnOpen}: {env: string; followOnOpen:boolean}) {
  const navigate = useNavigate();
  const {key, state} = useLocation();
  const [status,setStatus] = useState<Progress>();
  const [error,setError] = useState("");
  const [editing,setEditing] = useState(!env);
  const [initialized,setInitialized] = useState(!env);
  const [revision,setRevision] = useState(0);
  const [refreshing,setRefreshing] = useState(false);
  const follow = useRef(followOnOpen || Boolean(env && state?.follow === env));
  useEffect(() => {
    if (!env || editing) return;
    const controller = new AbortController();
    const {signal} = controller;
    let timer: number;
    setRefreshing(true);
    async function load() {
      try {
        const next = await api<Progress>("status",{env},signal);
        if (signal.aborted) return;
        if (next.env !== env) throw new Error("无法确认当前 VM 的进度，请刷新重试。");
        setStatus(next);
        setError("");
        if (next.state === "running") {
          follow.current = true;
          timer = window.setTimeout(load,1400);
        } else if (next.state === "complete" && next.deployed && follow.current) {
          follow.current = false;
          navigate("/instances/"+env,{replace:true});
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
  },[env,revision,navigate,editing]);

  function openProgress(name: string, started: boolean) {
    setEditing(false);
    setStatus(undefined);
    setError("");
    follow.current = started;
    const draft = !env ? {fromCreate:name, formKey:key}
      : state?.fromCreate === env ? {fromCreate:env, formKey:state.formKey} : {};
    navigate("/deploy/"+name,{replace:true,state:{...draft,follow:started ? name : ""}});
    window.scrollTo(0,0);
  }
  const canRetry = status && !status.record_error && ["idle","failed","action_required"].includes(status.state);
  return <main className={"wrap "+css.focusPage}>
    {!editing && <div className="page-head">
      <div><h1>初始化进度<small>{env}</small></h1>
        {status?.state==="running" && <p className="health">初始化在后台进行，关闭页面后可回来查看。</p>}
      </div>
      {env && <GlassButton tint={.82} id="refresh" className="quiet" disabled={refreshing} aria-busy={refreshing}
        onClick={()=>setRevision(r=>r+1)}><RefreshCw />{refreshing ? "正在刷新…" : "刷新进度"}</GlassButton>}
    </div>}
    {error && <p role="alert" className="incident">{error}</p>}
    {env && !editing && <section className={css.card+" "+css.progressPanel} id="progress">
      {status?.state==="running" && <StepBar current={4}/>}
      {status?.error && <p role="alert" className={css.error}>{status.error}</p>}
      {status ? <TaskProgress state={status.state} steps={status.steps} stale={!!error}/> :
        !error && <p role="status"><LoaderCircle className={css.spinner}/> 正在读取部署进度…</p>}
      <div className={css.buttons}>
        {status?.deployed && status.state!=="running" && !status.control_blocked && <Link className={css.link} to={"/instances/"+env}>打开 VM<ChevronRight /></Link>}
        {canRetry && <GlassButton material="tinted" id="retry" className={css.primary} onClick={() => {
          setInitialized(true); setEditing(true); window.scrollTo(0,0);
        }}>{status.state === "idle" ? "配置 VM" : "继续初始化"}</GlassButton>}
      </div>
    </section>}
    {initialized && <Configuration env={env} active={editing} run={name => openProgress(name,true)} inspect={name => openProgress(name,false)} />}
  </main>;
}

export default function Deployment({env = "",follow = false}: {env?: string;follow?:boolean}) {
  // Only reuse the draft when this tab advances from creation to its own progress.
  const { key, state } = useLocation();
  const formKey = env && state?.fromCreate !== env ? "instance-"+env : "draft-"+(state?.formKey || key);
  return <Workflow key={formKey} env={env} followOnOpen={follow} />;
}
