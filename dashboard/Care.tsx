import {GlassButton} from "./liquid-glass/glass-button";
import {GlassDialog, GlassDialogContent, GlassDialogTitle, GlassDialogDescription, GlassDialogClose, GlassDialogFooter} from "./liquid-glass/glass-dialog";
import {GlassPopover, GlassPopoverTrigger, GlassPopoverContent, GlassPopoverTitle, GlassPopoverClose} from "./liquid-glass/glass-popover";
import {createContext,useContext,useLayoutEffect,useEffect, useRef, useState, type ReactNode} from "react";
import {Link} from "react-router";
import {LoaderCircle, AppWindow, ArchiveRestore, ArrowRight, Brush, ChevronRight, Copy, Info, RefreshCw, ShieldCheck, Terminal} from "lucide-react";
import {api, simulation, watchAcceptance} from "./api";
import {restrictedCoreItem} from "./panel.js";
import css from "./Console.module.css";

const exitNotice = "通过专用代理访问 api.ipify.org 和 api6.ipify.org，对方可见来源。单独检测出口时，IPv4 匹配后还会经同一代理访问 IPinfo 查询地区和时区。若 IPv6 握手提前中断且本机条件符合，会向同一代理额外请求两次 IPv6 隧道和一次 IPv4 对照，均不发送 TLS 数据。";
export function Help({title, children}:{title:string; children:ReactNode}) {
  return <GlassPopover>
    <GlassPopoverTrigger className={css.help} type="button"><Info aria-hidden="true"/>{title}</GlassPopoverTrigger>
    <GlassPopoverContent over="edge" align="start" className={css.helpPanel}>
      <GlassPopoverTitle>{title}</GlassPopoverTitle>
      <div className={css.helpBody}>{children}</div>
      <GlassPopoverClose>关闭</GlassPopoverClose>
    </GlassPopoverContent>
  </GlassPopover>;
}

export function Command({value, compact=false}:{value:string; compact?:boolean}) {
  const [note, setNote] = useState("");
  useEffect(()=>setNote(""),[value]);
  useEffect(()=>{
    if (note!=="已复制") return;
    const timer = setTimeout(()=>setNote(""), 2200);
    return ()=>clearTimeout(timer);
  },[note]);
  const show = !compact || note==="请选中复制";
  return <div className={show ? css.command : undefined}>{show && <code>{value}</code>}
    <GlassButton type="button" size="sm" tint={.9} onClick={async()=>{
      try {await navigator.clipboard.writeText(value); setNote("已复制");}
      catch {setNote("请选中复制");}
    }} aria-live="polite"><Copy />{note || (compact ? "复制命令" : "复制")}</GlassButton></div>;
}

export function StartClaude({kind, name, command, disabled, children, onBusy}:{
  onBusy?:(active:boolean)=>void;
  kind:"vm"|"host"; name:string; command:string; disabled:boolean; children:ReactNode;
}) {
  const [busy, setBusy] = useState(false);
  const [result, setResult] = useState("");
  const [error, setError] = useState("");
  async function start(){
    if (busy || disabled) return;
    setBusy(true); onBusy?.(true); setError(""); setResult("");
    try {
      const response = await api<{opened:boolean;preview?:boolean}>("terminal", {kind,name,confirmed:true});
      if (!response.opened) throw new Error("终端未打开，请复制命令手动运行。");
      setResult(response.preview ? "模拟预览，不会打开真实终端。" : "已打开终端，请在新窗口查看启动结果。");
    } catch (e) { setError((e as Error).message); }
    finally { setBusy(false); onBusy?.(false); }
  }
  return <div className={css.launch} data-kind={kind}>
    <div className={css.line}>
      <GlassButton material="tinted" className={css.primary} disabled={busy || disabled} aria-busy={busy} onClick={start}>
        {busy ? <LoaderCircle aria-hidden="true"/> : <Terminal aria-hidden="true"/>}{busy ? "正在打开终端…" : "在终端启动 Claude Code"}
      </GlassButton>
      {kind==="host" && command && <Command value={command} compact/>}
      {!simulation && (kind==="vm" || command) && <Help title="首次登录">{children}</Help>}
      {!simulation && kind==="vm" && <Help title="查看命令"><Command value={command}/></Help>}
    </div>
    {error ? <p role="alert" className={css.error}>{error}</p> :
      (result || kind==="vm" || command) && <p role="status">{result || (simulation ? "只展示模拟回执，不会打开终端。" : kind==="vm" ? "启动前会核验隔离规则和公网出口。" : "启动时会联网核对出口。")}</p>}
  </div>;
}

const labels = {active:"运行中", inactive:"未运行", pass:"通过", fail:"未通过", found:"已发现", absent:"未发现", review:"需注意", manual:"无法自动验证",
  unknown:"无法确认", missing:"未找到", untested:"未测", na:"不适用", observed:"已采样"};
export interface Item {title:string; state:keyof typeof labels; detail?:string}
interface Scan {
  scan:string; items:Item[]; managed:string[];
  caches:{id:string; title:string}[];
  backups:{id:string;name:string;pending:boolean;date:number;labels:string[]}[];
}
interface Preview {name:string; changes:string[]; ticket:string; restore:boolean}

function Rows({items}:{items:Item[]}) {
  return <dl className={css.results}>{items.map(item=><div key={item.title}>
    <dt>{item.title}<span data-state={item.state}>{labels[item.state]}</span></dt>
    <dd>{item.detail}</dd>
  </div>)}</dl>;
}

function HostResults({items,online=false}:{items:Item[];online?:boolean}) {
  const restricted = restrictedCoreItem(items);
  const skipped = (i:Item)=>online && i.state==="untested" &&
    ["Chrome WebRTC 实测","Chrome IPv6 实测","Chrome 固定 IPv4"].includes(i.title);
  const issue = (i:Item)=>i!==restricted && (skipped(i) || ["fail","missing","unknown","review"].includes(i.state));
  const attention=items.filter(issue).length;
  const missingBrowser=items.some(skipped);
  const shown = items.slice()
    .sort((a,b)=>Number(issue(b))-Number(issue(a)));
  if (!items.length) return <p className={css.gate}>未取得检查结果</p>;
  return <>
    {online && <p role="status" className={attention ? css.gate : css.hostNote}>
      {missingBrowser && "浏览器采样未完成。"}
      {attention ? attention+" 项需关注，请查看下方展开的检查项。" : "已完成本次检测，手动核对项仍需自行确认。"}
    </p>}
    <div className="status-list">
    {shown.map(i=>
      <details key={i.title} open={issue(i)}>
        <summary>{i.title}<span data-state={i===restricted ? "restricted" : i.state}>{i===restricted ? "权限受限，未核实" : labels[i.state]}<ChevronRight aria-hidden="true"/></span></summary>
        <p>{i.detail || (skipped(i) ? "未取得浏览器采样，请核对浏览器状态后重新检测。" : "没有更多说明。")}</p>
      </details>)}
    </div>
  </>;
}

function Results({items,online=false}:{items:Item[];online?:boolean}) {
  const issues = items.filter(i=>["fail","review","missing","unknown"].includes(i.state));
  const highlights = items.filter(i=>online && !issues.includes(i) && /出口|实测/.test(i.title));
  const rest = items.filter(i=>!issues.includes(i) && !highlights.includes(i));
  const unchecked = items.filter(i=>i.state==="untested" || i.state==="manual").length;
  const passed = items.filter(i=>i.state==="pass").length;
  if (!items.length) return <p className={css.gate}>未取得检查结果</p>;
  return <>
    <p role="status" className={issues.length ? css.gate : undefined}>
      {issues.length ? issues.length+" 项需关注" : passed ? "已检查" : "共 "+items.length+" 项"}
      {passed > 0 && " · "+passed+" 项通过"}{unchecked > 0 && " · "+unchecked+" 项未测或无法自动验证"}
    </p>
    {issues.length > 0 && <Rows items={issues}/>}
    {highlights.length > 0 && <div className={css.highlights}>
      {highlights.map(i=><span key={i.title}>{i.title} · <strong data-state={i.state}>{labels[i.state]}</strong></span>)}
    </div>}
    {rest.length + highlights.length > 0 && <details><summary>{issues.length ? "其余检查" : "检查明细"}（{rest.length+highlights.length}）</summary><Rows items={[...highlights,...rest]}/></details>}
  </>;
}

export const NavigationLock=createContext<(delta:number)=>void>(()=>{});
export function useNavigationLock(active:boolean){
  const lock=useContext(NavigationLock);
  useLayoutEffect(()=>{
    if (!active) return;
    lock(1);
    return ()=>lock(-1);
  },[lock,active]);
}

export function Checkup(){
  const [data,setData]=useState<Scan>();
  const [preview,setPreview]=useState<Preview>();
  const [busy,setBusy]=useState(false);
  const [message,setMessage]=useState("");
  const [open,setOpen]=useState(false);
  useNavigationLock(busy && open);
  const inFlight=useRef(false);
  const mounted=useRef(true);
  const [failed,setFailed]=useState(false);
  async function run(action="scan", name="", backup="", selected:string[]=[]){
    if (inFlight.current) return;
    inFlight.current=true;setFailed(false);setBusy(true);setMessage("");
    if (action==="scan") setData(undefined);
    try {
      if (action==="scan" || action==="apply") {
        const report=await api<Scan>("checkup/"+action,action==="scan"?{}:{ticket:preview?.ticket,confirmed:true});
        setData(report);
        if(action==="apply") setMessage(preview?.restore?"已恢复原始资料并复查。":"已完成备份和复查。此操作不会注销账号。");
      } else {
        const plan=await api<Preview>("checkup/preview",{scan:data?.scan,action,name,backup,selected});
        setPreview({...plan,restore:action==="restore"});
        setOpen(true);
      }
    } catch(e) {
      setFailed(true);
      setMessage((e as Error).message);
      if (action==="apply" && mounted.current) {
        setData(undefined);
        setOpen(false);
        try {
          const updated=await api<Scan>("checkup/scan",{});
          if (mounted.current) setData(updated);
        } catch {
          setMessage(previous=>previous+" 未能更新备份列表，请重新扫描。");
        }
      }
    } finally {
      inFlight.current=false;
      setBusy(false);
      if(action==="apply") setOpen(false);
    }
  }
  useEffect(()=>{mounted.current=true;run();return ()=>{mounted.current=false;};},[]);
  const pending=data?.backups.some(b=>b.pending);
  return <main className={"wrap "+css.focusPage}>
    <div className="page-head">
      <div><h1>缓存与备份</h1>
        <p className="health">只扫描这台 Mac。清理前先备份，VM 磁盘和项目文件不受影响。</p>
      </div>
      <GlassButton tint={.82} className="quiet" disabled={busy} onClick={()=>run()}><RefreshCw />重新扫描</GlassButton>
    </div>
    <div role={failed ? "alert" : "status"} className={css.scanStatus}>{busy ? open ? "正在处理并复查…" : "正在检查…" : message}</div>
    {data && <div className={css.layout+" "+css.cleanup}>
      <div>
        <section className={css.card}>
          <h2><Brush/>历史缓存</h2>
          {data.caches.length ? <>
            <p>只移动以下缓存。下次打开 Claude Code 时可能重新生成。</p>
            {data.caches.map(item=><button key={item.id} className={css.hostRow} disabled={busy || pending}
              onClick={()=>run("cache","","",[item.id])}><strong>{item.title}</strong><span>预览清理</span><ArrowRight /></button>)}
            {data.caches.length>1 && <div className={css.buttons}>
              <GlassButton material="tinted" className={css.primary} disabled={busy || pending} onClick={()=>run("cache","","",data.caches.map(item=>item.id))}>
                预览清理这 {data.caches.length} 项</GlassButton></div>}
          </> : <p>没有发现可安全清理的缓存。</p>}
        </section>
        {data.managed.length>0 && <section className={css.card}>
          <h2><AppWindow/>重置专用浏览器</h2>
          <p>备份并重建专用 Chrome 资料，同时处理该环境的命令缓存。登录、扩展和偏好可能需要重新设置。</p>
          {data.managed.map(name=><button key={name} className={css.hostRow} disabled={busy || pending} onClick={()=>run("reset",name)}>
            <strong>{name}</strong><span>预览重置</span><ArrowRight /></button>)}
        </section>}
        <section className={css.card}>
          <h2><ShieldCheck/>本机检查</h2>
          <Results items={data.items}/>
          <details><summary>哪些内容会保留？</summary>
            <p>不会清除账号配置、系统钥匙串、Skills、MCP、项目或第三方工具。移动缓存不会注销账号。
            如需切换账号，请在原应用退出。启动文件只做静态检查，动态导入、IDE 和登录项需自行检查。</p>
            <Link className={css.link} to="/local">返回主机环境 <ArrowRight/></Link>
          </details>
        </section>
      </div>
      <aside>
        <section className={css.card}>
          <h2><ArchiveRestore/>备份与恢复</h2>
          {pending && <p className={css.gate}>上次操作中断，请先恢复对应资料。</p>}
          {!data.backups.length ? <p>暂无备份。清理后可以在这里恢复。</p> :
            <p>如果资料已变化，恢复会自动停止，避免覆盖新数据。</p>}
          {data.backups.map(b=><div key={b.id} className={css.backup}>
            <h3>{b.name || "历史缓存"}</h3><p>{new Date(b.date*1000).toLocaleString("zh-CN",{hour12:false})}</p>
            <p>{b.labels.join("、")}</p>
            <GlassButton material={b.pending?"tinted":"clear"} className={b.pending?css.primary:"quiet"} disabled={busy || (pending && !b.pending)} onClick={()=>run("restore","",b.id)}>{b.pending?"恢复中断操作":"预览恢复"}</GlassButton>
          </div>)}
          <details><summary>备份位置</summary><code>~/DevTools/state/claude-env-kit/backups</code>
            <p>备份可能含有浏览器资料，请保存在本机。</p></details>
        </section>
      </aside>
    </div>}
    <GlassDialog alert open={open} onOpenChange={setOpen} dismissible={!busy}
      onOpenChangeComplete={shown=>{if(!shown)setPreview(undefined);}}>
      <GlassDialogContent solid className="panel-dialog">
        <GlassDialogTitle>{preview?.name || "历史缓存"} · {preview?.restore?"恢复原资料":"备份与处理"}</GlassDialogTitle>
        <div className={css.dialogBody} tabIndex={0}>
          <GlassDialogDescription>{preview?.restore?"将原资料移回原位，新创建且未变化的资料保留在备份内。":preview?.name?
            "将以下项目移入私有备份。专用资料目录会重新初始化，登录、扩展和偏好可能需要重新设置。":
            "只把以下缓存移入私有备份，原工具下次启动时可能重新生成。"}</GlassDialogDescription>
          <ul>{preview?.changes.map(c=><li key={c}>{c}</li>)}</ul>
          <p>请先退出相关应用。钥匙串不会更改，新资料变化后将停止自动恢复。</p>
        </div>
        <GlassDialogFooter>
          <GlassDialogClose disabled={busy}>取消</GlassDialogClose>
          <GlassButton material="tinted" size="lg" pull={false} className={css.danger} disabled={busy||!preview}
            aria-busy={busy} onClick={()=>run("apply")}>{busy ? <><LoaderCircle/>正在处理并复查…</> : preview?.restore?"确认恢复":"确认备份并处理"}</GlassButton>
        </GlassDialogFooter>
      </GlassDialogContent>
    </GlassDialog>
  </main>;
}

interface Report {can_measure?:boolean;ticket:string;items:Item[];online:boolean;expires:number}
export function Acceptance({kind,name,disabled=false,login}:{
  kind:"host"; name:string; disabled?:boolean; login?:string;
}) {
  // The API binds tickets to a phase. Both phases run the same checks.
  const phase = login==="ready" ? "after" : "before";
  const [report,setReport]=useState<Report>();
  const [prior,setPrior]=useState<Item[]>();
  const [error,setError]=useState("");
  const [busy,setBusy]=useState(false);
  const [pending,setPending]=useState("");
  const [guide,setGuide]=useState("");
  const measurement=useRef<AbortController | null>(null);
  const stopWatching=useRef<(() => void) | null>(null);
  const ny=name==="ny";
  const [onlineCheck,setOnlineCheck]=useState(false);
  useNavigationLock(onlineCheck && busy);
  async function measure(online=false){
    stopWatching.current?.();
    measurement.current?.abort();
    measurement.current=new AbortController();
    const {signal}=measurement.current;
    let offlineItems:Item[] | undefined;
    setOnlineCheck(online);
    setPrior(undefined);setReport(undefined);setError("");setBusy(true);
    try{
      const subject={kind,name,phase};
      let result=await api<Report>("accept/read",subject,signal);
      if(signal.aborted) return;
      if(online) {
        if (result.can_measure!==true) {
          setReport({...result,online:false,expires:Date.now()+180000});
          setError("本机检查未通过，请先处理下方未通过的项目。");
          return;
        }
        offlineItems=result.items;
        setPending(result.ticket);
        result=await api<Report>("accept/test",{...subject,ticket:result.ticket,confirmed:true},signal);
      }
      if(!signal.aborted)setReport({...result,online,expires:Date.now()+180000});
    }catch(e){
      if(!signal.aborted){
        // Only a failed online request can expose the preceding offline snapshot.
        setPrior(offlineItems);
        setError((e as Error).message);
      }
    }
    finally{if(!signal.aborted){setBusy(false);setPending("");setGuide("");}}
  }
  useEffect(()=>{
    measure();
    return ()=>measurement.current?.abort();
  },[kind,name,phase]);
  useEffect(()=>{
    if(!ny || !pending || guide)return;
    const controller=new AbortController();
    const timer=window.setInterval(async()=>{
      try {
        const data=await api<{guide:string}>("accept/guide",{ticket:pending},controller.signal);
        if(!controller.signal.aborted && data.guide)setGuide(data.guide);
      } catch { /* The result request reports completion or failure. */ }
    },800);
    return ()=>{controller.abort();window.clearInterval(timer);};
  },[ny,pending,guide]);
  useEffect(()=>{
    if(!report)return;
    stopWatching.current=watchAcceptance({kind,name,phase,ticket:report.ticket},report.expires,
      message=>{
        setReport(undefined);
        setError(message);
      });
    return stopWatching.current;
  },[report]);
  const canMeasure=report?.online || report?.can_measure===true;
  return <div className={css.inspection}>
    <p>联网检测会核对专用代理，再{ny ? "在已打开的原装专用 Chrome 中只读采样" : "打开专用 Chrome 采样"}。浏览器会向 ipify 分别请求 IPv4 和 IPv6，并尝试 Google STUN。服务方可见连接来源，即使浏览器无法读取结果。</p>
    {ny && !report?.online && <p>请先从原入口打开 NY 专用 Chrome。检测时需要在该窗口打开一次性链接。</p>}
    <div className={css.line}>
      <strong>{busy ? pending ? "正在联网检测…" : "正在检查环境…" :
        report?.online ? "本次联网结果" : "本地环境检查"}</strong>
      <span>{report && !report.online && new Date(report.expires-180000).toLocaleTimeString("zh-CN",{hour12:false})+" · "}账号登录无法验证</span>
      <GlassButton material="tinted" className={css.primary+" "+css.push} aria-busy={busy} disabled={disabled || busy} onClick={()=>measure(canMeasure)}>
        <RefreshCw aria-hidden="true"/>{busy ? "检测中…" : !canMeasure ? "重新检查环境" : report?.online ? "重新联网检测" : "联网检测出口与 Chrome"}</GlassButton>
    </div>
    {busy && onlineCheck && <div className={css.measurement}>
      <p role="status">{guide ? "等待 NY 专用 Chrome 回传检测结果。" : pending ?
        "正在核对出口和浏览器。浏览器采样最多等待约 65 秒，请保持此页打开。" : "正在重新核对本机环境，通过后才会联网。"}</p>
      {guide && <div className={css.maintenance} aria-live="polite"><h3>在 NY 专用 Chrome 中打开</h3>
      <p>复制到该窗口的地址栏，链接约一分钟内有效，请勿分享。</p><Command value={guide}/></div>}
    </div>}
    {report?.online && <small>检测完成于 {new Date(report.expires-180000).toLocaleTimeString("zh-CN",{hour12:false})} · 3 分钟有效</small>}
    {report && <HostResults items={report.items} online={report.online}/>}
    {!busy && !report && error && prior && <details>
      <summary>查看联网前的本地检查（仅供参考）</summary>
      <HostResults items={prior}/>
    </details>}
    {error && <p role="alert" className={css.error}>{error}</p>}
    <div className={css.line+" "+css.resultActions}>
    <Help title="检测范围与隐私">
      <p>{exitNotice}</p>
      <p>仅在本机控制器中匹配探针的连接，不检查其他应用是否共用节点。不会调用模型，也不采集 Claude Code 业务流量。出口相同无法证明路径相同或 DNS 无泄漏。</p>
      <p>WebRTC 使用 stun.l.google.com。Chrome 仅向本机回传 IPv4 用于比对，IPv6 和候选地址只回传分类。请勿分享采样链接。</p>
      <p>在专用入口用 /status 查看登录身份和计费方式。联网结果最多保留三分钟，未测项目不计为通过。</p>
    </Help>
    {canMeasure && <button type="button" className={css.link} disabled={busy || disabled}
      onClick={()=>measure()}><RefreshCw/>重新检查环境</button>}
    </div>
  </div>;
}
