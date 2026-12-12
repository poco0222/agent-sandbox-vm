import { useEffect, useRef, useState, type FormEvent } from "react";
import { Link, useLocation, useNavigate } from "react-router";
import { Check, ChevronRight, Circle, FileSearch, Globe, Network, RefreshCw, Server, Settings2 } from "lucide-react";
import { api, stages, type Progress } from "./api";
import { deploymentRequest } from "./request";
import Picker from "./Picker";
import css from "./Console.module.css";

interface Subscription { id: string; label: string; nodes: string[] }
interface Preview {
  ticket: string; summary: string; requires_maintenance: boolean; landing_server: string;
  host_maintenance: boolean; vm_maintenance: boolean; mounts: string[]; host_port: number;
  ports: { SSH_LOCAL_PORT: number; ORCA_PORT: number; BROWSER_VNC_PORT: number };
}

const protocols = [
  {value:"socks5", label:"SOCKS5"}, {value:"http", label:"HTTP"},
  {value:"ss", label:"Shadowsocks"}, {value:"trojan", label:"Trojan"},
  {value:"vless", label:"VLESS"}, {value:"vmess", label:"VMess"},
];
const ciphers = ["aes-128-gcm","aes-256-gcm","chacha20-ietf-poly1305","2022-blake3-aes-128-gcm","2022-blake3-aes-256-gcm"]
  .map(value => ({value, label:value}));

function Landing({onServer, invalidate}: {onServer: (text: string) => void; invalidate: () => void}) {
  const [manual,setManual] = useState(true);
  const [protocol,setProtocol] = useState("socks5");
  const [cipher,setCipher] = useState(ciphers[0].value);
  const [tls,setTls] = useState(false);
  const basic = ["socks5","http"].includes(protocol);
  const uuid = ["vless","vmess"].includes(protocol);
  return <section className={css.card}>
    <div className={css.heading}>
      <h2><Server />落地 VPS</h2>
      <div className="segmented" id="landing-mode" role="group" aria-label="配置方式">
        {["手动填写","导入单节点"].map((mode, i) => <button key={mode} type="button"
          aria-pressed={manual === (i === 0)} onClick={() => {
            if (manual === (i === 0)) return;
            invalidate();
            setManual(i === 0);
            onServer("");
          }}>{mode}</button>)}
      </div>
    </div>
    {manual ? <div className={css.fields}>
      <Picker label="代理协议" name="protocol" value={protocol} options={protocols}
        onSelect={value => { invalidate(); setProtocol(value); }} />
      <label>连接地址<input id="server" name="server" required maxLength={15} placeholder="IPv4" onChange={e => onServer(e.target.value.trim())} /></label>
      <label>端口<input id="port" name="port" type="number" min="1" max="65535" placeholder="443" required /></label>
      {basic && <label>用户名（可选）<input id="username" name="username" maxLength={512} /></label>}
      {uuid ? <label key="uuid">UUID<input id="uuid" name="uuid" type="password" autoComplete="new-password" maxLength={128} required /></label>
        : <label key="password">密码{basic && "（可选）"}<input id="password" name="password" type="password" autoComplete="new-password" maxLength={4096} required={!basic} /></label>}
      {protocol === "ss" && <Picker label="加密方式" name="cipher" options={ciphers} value={cipher}
        onSelect={value => { invalidate(); setCipher(value); }} />}
      {(basic || uuid) && <label className={css.check}><input type="checkbox" id="tls" name="tls" checked={tls} onChange={e=>setTls(e.target.checked)} />启用 TLS</label>}
      {(protocol === "trojan" || (tls && (basic || uuid))) &&
        <label>服务器名称（SNI，可选）<input id="sni" name="sni" maxLength={253} /></label>}
    </div> : <>
      <label>选择 Mihomo 单节点配置<input type="file" id="landing-file" name="landing-file" required accept=".json,.yaml,.yml"
        onChange={e=>onServer(e.target.files?.length ? "已选择配置文件" : "")}/></label>
      <p>支持含一个代理节点的 JSON 或 YAML 文件，最多 48 KB，可包含传输扩展。</p>
    </>}
  </section>;
}

function Configuration({env, active, run, inspect}: {
  env: string; active: boolean; run: (name:string) => void; inspect: (name:string) => void;
}) {
  const [controller] = useState(() => new AbortController());
  const {signal} = controller;
  const [name,setName] = useState(env);
  const [ip,setIP] = useState("");
  const [server,setServer] = useState("");
  const [subscriptions,setSubscriptions] = useState<Subscription[]>([]);
  const [subscription,setSubscription] = useState("");
  const [node,setNode] = useState("");
  const [source,setSource] = useState("");
  const [gate,setGate] = useState("");
  const [busy,setBusy] = useState("");
  const [preview,setPreview] = useState<Preview>();
  const [confirmed,setConfirmed] = useState(false);
  const [error,setError] = useState("");
  const nameInput = useRef<HTMLInputElement>(null);
  const previewTitle = useRef<HTMLHeadingElement>(null);
  const nodes = subscriptions.find(item=>item.id===subscription)?.nodes ?? [];
  const count = subscriptions.reduce((total,item)=>total+item.nodes.length,0);
  function invalidate() {
    setPreview(undefined);
    setConfirmed(false);
    setError("");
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
      setGate("未找到可解析的首跳节点。请在 Clash 选择已有订阅并准备本地缓存，或指定已有订阅文件后重新检测。");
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
      setError("预览已失效，请重新执行离线预览。");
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
    if (!node || busy || !active) return;
    invalidate();
    const fields = new FormData(event.currentTarget);
    setBusy("preview");
    try {
      const body = await deploymentRequest(fields);
      const plan = await api<Preview>("preview",body,signal);
      if (!Array.isArray(plan.mounts) || !plan.summary || !plan.host_port || !plan.ports?.SSH_LOCAL_PORT ||
          !plan.ports.ORCA_PORT || !plan.ports.BROWSER_VNC_PORT ||
          plan.requires_maintenance !== (plan.host_maintenance || plan.vm_maintenance)) {
        api("preview/cancel", {ticket:plan.ticket}).catch(()=>{});
        throw new Error("预览信息不完整，请重新预览。");
      }
      if (!signal.aborted) setPreview(plan);
    } catch(e) { setError((e as Error).message); }
    finally { setBusy(""); }
  }
  async function start() {
    if (!preview || busy || !active || (preview.requires_maintenance && !confirmed)) return;
    setBusy("run");
    setError("");
    try {
      const result = await api<{env:string}>("run",{ticket:preview.ticket,maintenance:confirmed},signal);
      if (signal.aborted) return;
      invalidate();
      run(result.env);
    } catch(e) {
      if ((e as {status?:number}).status === 409) invalidate();
      setError((e as Error).message);
    } finally { setBusy(""); }
  }
  return <div className={css.layout} hidden={!active}>
    <form id="configuration" method="post" autoComplete="off" spellCheck={false} onSubmit={prepare} onChange={invalidate}>
      <fieldset disabled={Boolean(busy) || !active}>
        <section className={css.card}>
          <div className={css.heading}>
            <h2><Network />首跳订阅</h2>
            <button id="detect" aria-busy={busy === "detect"} type="button" className="quiet" onClick={detect}><RefreshCw />{busy === "detect" ? "检测中…" : "重新检测"}</button>
          </div>
          <p role="status" className={!count && !busy ? css.gate : undefined}>{count ? `找到 ${count} 个可用首跳节点。` : gate}</p>
          {count > 0 && <div className={css.fields}>
            <Picker label="订阅来源" name="subscription" value={subscription} placeholder="选择订阅来源" searchable
              options={subscriptions.map(item => ({value:item.id, label:item.label}))}
              onSelect={value => { invalidate(); choose(subscriptions.find(s => s.id === value)); }} />
            <Picker label="首跳节点" name="node" value={node} placeholder="选择首跳节点" searchable disabled={!nodes.length}
              options={nodes.map(value => ({value, label:value}))}
              onSelect={value => { invalidate(); setNode(value); }} />
          </div>}
          <details><summary>使用已有订阅文件</summary>
            <label>订阅文件绝对路径<input id="source-file" name="source-file" placeholder="/path/to/subscription.yaml" maxLength={4096}
              value={source} onChange={e => {
                setSource(e.target.value); setSubscriptions([]); choose(); setGate("订阅文件已更改，请重新检测。");
              }} onKeyDown={e => {if (e.key==="Enter") {e.preventDefault(); detect();}}} /></label>
          </details>
        </section>
        <div hidden={!count}>
          <Landing onServer={setServer} invalidate={invalidate} />
          <section className={css.card}>
            <div className={css.heading}><h2><Settings2 />实例与预期出口</h2></div>
            <div className={css.fields}>
              <label>实例名<input id="env" name="env" ref={nameInput} required maxLength={32} autoCapitalize="none" pattern="[a-z][a-z0-9]*(-[a-z0-9]+)*"
                placeholder="review" value={name} readOnly={Boolean(env)} onChange={e => setName(e.target.value)} /></label>
              <label>预期公网出口 IP<input id="egress-ip" name="egress-ip" required maxLength={15} placeholder="IPv4" value={ip} onChange={e=>setIP(e.target.value)} /></label>
              <label>预期时区<input id="timezone" name="timezone" required maxLength={128} placeholder="America/Los_Angeles" /></label>
            </div>
            <label>只读目录（可选，每行一个绝对路径）<textarea id="mounts" name="mounts" maxLength={8192} rows={2} placeholder="/path/to/project" /></label>
            <label className={css.check}><input id="agentspeed" name="agentspeed" type="checkbox" />安装 AgentSpeed 只读采集</label>
            <details><summary>指定本机离线材料</summary>
              <label>离线材料（JSON 对象）<textarea id="assets" name="assets" rows={3} maxLength={8192} /></label>
              <p>支持 lima、image、mihomo、claude、orca，每项包含绝对路径 path 和 SHA-256 值 sha256。</p>
            </details>
          </section>
        </div>
      </fieldset>
    </form>
    <aside>
      <section className={css.route}>
        <h2><Globe />两跳连接</h2>
        <ol>{[["VM", name, "待填写实例"], ["宿主首跳", node, count ? "待选择首跳节点":"待检测订阅"],
          ["落地 VPS", preview?.landing_server || server, "待填写连接配置"], ["公网出口", ip, "待填写预期 IP"]]
          .map(([title,text,hint])=><li key={title} data-filled={Boolean(text)}><span>{title}</span><strong>{text || hint}</strong></li>)}</ol>
        {count > 0 && <div className={css.routeActions}>
          {!node && <p>请先选择{subscription ? "首跳节点" : "订阅来源和首跳节点"}</p>}
          {!env && <button type="button" id="check-existing" disabled={Boolean(busy)} onClick={() => {
            if (!nameInput.current?.reportValidity()) return;
            if (name === "example") {setError("example 为保留名称，请更换实例名。"); return;}
            invalidate();
            inspect(name);
          }}>查看此实例进度<ChevronRight /></button>}
          <button id="preview-button" form="configuration" type="submit" disabled={!node || Boolean(busy) || !active}>
            <FileSearch />{busy === "preview" ? "正在预览…" : preview ? "重新预览" : "离线预览"}
          </button>
        </div>}
      </section>
      {error && !preview && <p role="alert" className="incident">{error}</p>}
      {preview && <section className={css.card} id="preview">
        <h2 tabIndex={-1} ref={previewTitle}>离线预览</h2>
        <p className={css.summary}>{preview.summary}</p>
        <p>首跳 {preview.host_port} · SSH {preview.ports.SSH_LOCAL_PORT} · Orca {preview.ports.ORCA_PORT} · 浏览器 {preview.ports.BROWSER_VNC_PORT}</p>
        {preview.mounts.length > 0 && <details id="mount-list">
          <summary>核对 {preview.mounts.length} 个只读目录</summary>
          <ol>{preview.mounts.map(path=><li key={path}><code>{path}</code></li>)}</ol>
        </details>}
        <div className={css.maintenance} data-required={preview.requires_maintenance}>
          <strong>{preview.requires_maintenance ? "需要维护窗口" : "维护已有实例（可选）"}</strong>
          <p>{preview.host_maintenance ? "将更改共享 Clash 配置，可能中断当前代理连接。" : "共享 Clash 配置不变。"}
            {preview.vm_maintenance && "将调整已有 VM 的连接，可能短暂中断。"}</p>
          <label className={css.check}><input id="confirm-maintenance" type="checkbox" checked={confirmed} disabled={Boolean(busy)} onChange={e=>setConfirmed(e.target.checked)} />
            {preview.requires_maintenance ? "我确认执行上述维护" : "允许维护此 VM 实例"}
          </label>
        </div>
        {error && <p role="alert" className={css.error}>{error}</p>}
        <div className={css.buttons}>
          <button type="button" className="quiet" disabled={Boolean(busy)} onClick={()=>{
            invalidate();
            document.getElementById("preview-button")?.focus();
          }}>取消预览</button>
          <button id="start" className={css.primary} disabled={Boolean(busy) || (preview.requires_maintenance && !confirmed)} onClick={start}>
            {busy === "run" ? "正在提交…" : env ? "继续部署" : "开始部署"}<ChevronRight />
          </button>
        </div>
      </section>}
    </aside>
  </div>;
}

function Workflow({env}: {env: string}) {
  const navigate = useNavigate();
  const {key, state} = useLocation();
  const [status,setStatus] = useState<Progress>();
  const [error,setError] = useState("");
  const [editing,setEditing] = useState(!env);
  const [initialized,setInitialized] = useState(!env);
  const [revision,setRevision] = useState(0);
  const follow = useRef(Boolean(env && state?.follow === env));
  useEffect(() => {
    if (!env || editing) return;
    const controller = new AbortController();
    const {signal} = controller;
    let timer: number;
    async function load() {
      try {
        const next = await api<Progress>("status",{env},signal);
        if (signal.aborted) return;
        if (next.env !== env) throw new Error("无法确认当前实例的进度，请刷新重试。");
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
  return <main className="wrap">
    <div className="page-head">
      <div>
        <h1>{env ? `${editing ? "继续部署" : "部署进度"} · ${env}` : "创建实例"}</h1>
        <p className="health">{editing ? "选择首跳节点和落地 VPS，离线预览后再确认部署。" : "部署在本机后台运行。刷新页面可继续查看。"}</p>
      </div>
      {env && !editing && <button id="refresh" className="quiet" onClick={()=>setRevision(r=>r+1)}><RefreshCw />刷新进度</button>}
      {env && editing && <button className="quiet" onClick={()=>setEditing(false)}>返回部署进度</button>}
    </div>
    {error && <p role="alert" className="incident">{error}</p>}
    {env && !editing && <section className={css.card} id="progress">
      <div className={css.heading}>
        <h2>部署步骤</h2><strong role="status" data-state={status?.state}>{status ? stages[status.state] : "正在读取…"}</strong>
      </div>
      {status?.error && <p role="alert" className={css.error}>{status.error}</p>}
      <ol className={css.steps}>
        {status?.steps.map(step => <li key={step.id} data-state={step.state}>
          {step.state === "complete" ? <Check /> : <Circle />}
          <strong>{step.label}</strong><p>{step.message}</p><span>{stages[step.state]}</span>
        </li>)}
      </ol>
      <div className={css.buttons}>
        {status?.deployed && !status.control_blocked && <Link className={css.link} to={"/instances/"+env}>查看详情<ChevronRight /></Link>}
        {canRetry && <button id="retry" className={css.primary} onClick={() => {
          setInitialized(true); setEditing(true); window.scrollTo(0,0);
        }}>{status.state === "idle" ? "配置实例" : "修正后继续部署"}</button>}
      </div>
    </section>}
    {initialized && <Configuration env={env} active={editing} run={name => openProgress(name,true)} inspect={name => openProgress(name,false)} />}
  </main>;
}

export default function Deployment({env = ""}: {env?: string}) {
  // Only reuse the draft when this tab advances from creation to its own progress.
  const { key, state } = useLocation();
  const formKey = env && state?.fromCreate !== env ? "instance-"+env : "draft-"+(state?.formKey || key);
  return <Workflow key={formKey} env={env} />;
}
