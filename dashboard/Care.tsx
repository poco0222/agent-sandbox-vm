import {useEffect, useRef, useState} from "react";
import {Link} from "react-router";
import {Activity, ArchiveRestore, ArrowRight, ClipboardCheck, RefreshCw, ShieldCheck} from "lucide-react";
import {api, watchAcceptance} from "./api";
import {Command, exitNotice} from "./Local";
import css from "./Console.module.css";

const labels = {active:"运行中", inactive:"未运行", pass:"通过", fail:"未通过", found:"已发现", absent:"未发现", review:"请核对", manual:"需本人核对",
  unknown:"无法确认", missing:"未找到", untested:"未测", na:"不适用", observed:"已采样"};
interface Item {title:string; state:keyof typeof labels; detail:string}
interface Scan {
  scan:string; items:Item[]; managed:string[];
  caches:{id:string; title:string}[];
  backups:{id:string;name:string;pending:boolean;date:number;labels:string[]}[];
}
interface Preview {name:string; changes:string[]; ticket:string; restore:boolean}

function Results({items}:{items:Item[]}) {
  return <dl className={css.results}>{items.map(item=><div key={item.title}>
    <dt>{item.title}<span data-state={item.state}>{labels[item.state]}</span></dt>
    <dd>{item.detail}</dd>
  </div>)}</dl>;
}

export function Checkup(){
  const [data,setData]=useState<Scan>();
  const [selected,select]=useState<string[]>([]);
  const [preview,setPreview]=useState<Preview>();
  const [consent,setConsent]=useState(false);
  const [busy,setBusy]=useState(false);
  const [message,setMessage]=useState("");
  const dialog=useRef<HTMLDialogElement>(null);
  async function run(action="scan", name="", backup=""){
    setBusy(true);setMessage("");
    try {
      if (action==="scan" || action==="apply") {
        const report=await api<Scan>("checkup/"+action,action==="scan"?{}:{ticket:preview?.ticket,confirmed:consent});
        setData(report);select([]);
        if(action==="apply") setMessage(preview?.restore?"已恢复原始资料并复查。":"已完成备份和复查。登录状态仍需本人核对。");
      } else {
        const plan=await api<Preview>("checkup/preview",{scan:data?.scan,action,name,backup,selected:action==="cache"?selected:[]});
        setPreview({...plan,restore:action==="restore"});setConsent(false);
        dialog.current?.showModal();
      }
    } catch(e) {setMessage((e as Error).message);}
    finally {setBusy(false);if(action==="apply"){dialog.current?.close();setPreview(undefined);}}
  }
  useEffect(()=>{run();},[]);
  return <main className="wrap">
    <div className="page-head"><div><h1>环境体检</h1>
      <p className="health">仅查看本机 · 无需订阅或部署 · 不启动应用、不访问公网</p></div>
      <button className="quiet" disabled={busy} onClick={()=>run()}><RefreshCw />重新体检</button>
    </div>
    <div className={css.layout}><section className={css.card}>
      <h2><Activity />本机检查</h2><p>已有配置可以保留。未发现只表示在已知位置没有找到，动态加载的设置需本人检查。</p>
      {data && <Results items={data.items}/>}
    </section>
    <aside>
      <section className={css.card}>
        <h2><ShieldCheck />保留原数据，创建独立环境</h2>
        <p>推荐。为 Claude Code 和 Chrome 分配专用目录。创建 VM 也无需先清理这台 Mac。</p>
        <div className={css.buttons}><Link className={css.link} to="/deploy">创建 VM</Link>
          <Link className={css.primary} to="/local" state={{create:true}}>新建主机环境 <ArrowRight /></Link></div>
      </section>
      <section className={css.card}>
        <h2>按需处理</h2><p>先退出 Claude Code、Desktop 和所选专用 Chrome。操作前会再请你确认。</p>
        <div role="status" className={css.gate}>{busy?"正在核对…":message}</div>
        <h3>重置受管主机</h3>
        <p>备份后重新初始化专用 Chrome。命令目录仅含已知缓存时重建，含自定义内容时仅处理已知缓存。项目、Skills、MCP、账号配置和钥匙串不清理。</p>
        {data && !data.managed.length && <p>暂无可重置的受管环境。原装环境只读。</p>}
        {data?.managed.map(name=><button key={name} className={css.hostRow} disabled={busy} onClick={()=>run("reset",name)}>
          <strong>{name}</strong><span>预览重置</span><ArrowRight /></button>)}
        <h3>选择历史缓存</h3><p>仅处理原始 Claude Code 目录中的指定项目。原工具下次运行可能重新生成缓存。</p>
        {data?.caches.map(item=><label key={item.id} className={css.check}>
          <input type="checkbox" checked={selected.includes(item.id)} disabled={busy}
            onChange={e=>select(e.target.checked?[...selected,item.id]:selected.filter(k=>k!==item.id))}/>{item.title}</label>)}
        {data && (data.caches.length?<button className={css.link} disabled={busy||!selected.length} onClick={()=>run("cache")}>预览所选缓存</button>:
          <p>未发现可安全处理的缓存。</p>)}
        <details><summary>其他项目如何处理？</summary>
          <p>在原应用导出配置并退出旧账号。核对上方列出的启动文件，备份后只移除本人确认不再需要的变量设置。
          检查 IDE 和第三方工具是否再次注入。重开终端运行 asvm，重新体检。勿粘贴密钥或删除整个配置目录。</p></details>
      </section>
      <section className={css.card}><h2><ArchiveRestore />私有备份</h2>
        <p>恢复会核对原件和新资料，已有变化时停止。请先保留两份资料，必要时在本人目录内手动核对。</p>
        <code>~/DevTools/state/claude-env-kit/backups</code>
        {data && !data.backups.length && <p>暂无待恢复的备份。</p>}
        {data?.backups.map(b=><div key={b.id}>
          <h3>{b.name || "历史缓存"} · {new Date(b.date*1000).toLocaleString()}</h3>
          <p>{b.labels.join("、")}</p>
          <button className={css.link} disabled={busy} onClick={()=>run("restore","",b.id)}>{b.pending?"恢复中断操作":"预览恢复"}</button>
        </div>)}
      </section>
    </aside></div>
    <dialog className={css.dialog+" "+css.card} ref={dialog} aria-label="确认资料变更" onCancel={e=>{if(busy)e.preventDefault();}}>
      <h2>{preview?.name || "历史缓存"} · {preview?.restore?"恢复原资料":"备份与处理"}</h2>
      <p>{preview?.restore?"将原资料移回原位，新创建且未变化的资料保留在备份内。":preview?.name?
        "将以下项目移入私有备份。专用资料目录会重新初始化，登录、扩展和偏好可能需要重新设置。":
        "只把以下缓存移入私有备份，原工具下次启动时可能重新生成。"}</p>
      <ul>{preview?.changes.map(c=><li key={c}>{c}</li>)}</ul>
      <p>系统钥匙串和登录状态需本人另行核对。新资料变化后，自动恢复会停止。</p>
      <label className={css.check}><input type="checkbox" checked={consent} onChange={e=>setConsent(e.target.checked)}/>我已退出相关应用并核对所选范围</label>
      <div className={css.buttons}><button className="quiet" disabled={busy} onClick={()=>dialog.current?.close()}>取消</button>
        <button className={css.danger} disabled={busy||!consent} onClick={()=>run("apply")}>{preview?.restore?"确认恢复":"确认备份并处理"}</button></div>
    </dialog>
  </main>;
}

interface Report {ticket:string;items:Item[];online:boolean;expires:number}
export function Acceptance({kind,name}:{kind:string;name:string}) {
  const [phase,setPhase]=useState("before");
  const [report,setReport]=useState<Report>();
  const [error,setError]=useState("");
  const [busy,setBusy]=useState(false);
  const [consent,confirm]=useState(false);
  const [method,setMethod]=useState("");
  const [manual,setManual]=useState<string[]>([]);
  const [pending,setPending]=useState("");
  const [guide,setGuide]=useState("");
  const measurement=useRef<AbortController | null>(null);
  const stopWatching=useRef<(() => void) | null>(null);
  const vm=kind==="vm";
  const ny=!vm && name==="ny";
  function clear(){setReport(undefined);confirm(false);setManual([]);setMethod("");}
  async function measure(online=false){
    stopWatching.current?.();
    measurement.current?.abort();
    measurement.current=new AbortController();
    const {signal}=measurement.current;
    const extra=online?{ticket:report?.ticket,confirmed:consent}:{};
    if(online && report)setPending(report.ticket);
    clear();setError("");setBusy(true);
    try{
      const result=await api<Report>("accept/"+(online?"test":"read"),{kind,name,phase,...extra},signal);
      if(!signal.aborted)setReport({...result,online,expires:Date.now()+180000});
    }catch(e){if(!signal.aborted)setError((e as Error).message);}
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
      message=>{clear();setError(message);});
    return stopWatching.current;
  },[report]);
  const instructions=phase==="before"
    ? [vm?"已在客机核对旧登录和目标账号":"已核对旧登录和钥匙串，确认使用正确账号","已核对项目设置与第三方注入来源"]
    : ["已在专用环境本人登录并核对账号","已核对命令端与浏览器的登录身份"];
  if(vm) instructions.push("已在客机核对 Firefox 资料和启动参数","已用客机 Firefox 核对出口与命令端一致");
  return <main className="wrap">
    <div className="page-head"><div><h1>{ny?"NY":name} · {vm?"VM 验收":"主机验收"}</h1>
      <p className="health">每次重新采样 · 切换阶段清除原结果 · 人工确认仅在本页有效</p></div>
      <div className="segmented" role="group" aria-label="验收阶段">
        {["before","after"].map(v=><button key={v} disabled={busy} aria-pressed={phase===v} onClick={()=>setPhase(v)}>
          {v==="before"?"登录前":"登录后"}</button>)}
      </div></div>
    <div className={css.layout}><section className={css.card}>
      <div className={css.heading}><h2><Activity />{pending?"正在联网实测":report?.online?"本次联网实测":"本机只读检查"}</h2>
        <button className="quiet" disabled={busy} onClick={()=>measure()}><RefreshCw />重新检查</button></div>
      <p role="status">{busy?"正在检查，请保持页面打开…":error || "未测项目不计为通过。结果最多保留三分钟，配置或登录状态变化后请重测。"}</p>
      {guide && <div aria-live="polite"><h3>在已打开的 NY 专用 Chrome 中采样</h3>
        <p>请立即复制到该窗口地址栏打开。链接约一分钟内有效，只用于本次采样，请勿分享。</p>
        <Command value={guide}/></div>}
      {report && <Results items={report.items}/>}
    </section>
    <aside><section className={css.card}><h2>主动联网</h2>
        {vm && <p>VM 启动服务、网络服务、防火墙、DNS、IPv6、时区、宿主代理、隧道和首跳检查须通过。明确没有活动连接时可继续采样。</p>}
        {ny && <p>NY 只读。网页不会执行原装脚本、启动浏览器或修改偏好。请先通过本人信任的原入口打开 NY 专用 Chrome，重新检查后再确认。参数匹配且网络检查符合条件时会显示采样链接。</p>}
        <p>{vm?"运行中的客机将访问 ipinfo.io，必要时访问 1.1.1.1，启用信誉检查时还会访问 fuck-claude.vercel.app。实例保留最近一次出口样本。会使用专用 Firefox 或临时会话，不启动已停 VM。":
          exitNotice + "浏览器采样使用专用 Chrome 和一次性本机页面，普通浏览器结果无效。"}</p>
        <p>WebRTC 会尝试访问 stun.l.google.com{vm && " 和备用主机 stun1.l.google.com"}。服务提供方可看到连接来源。不会调用模型或提交账号信息。</p>
        <label className={css.check}><input type="checkbox" checked={consent} disabled={!report || report.online}
          onChange={e=>confirm(e.target.checked)}/>同意本次联网与浏览器采样</label>
        <div className={css.buttons}>{report?.online?<button className="quiet" onClick={()=>measure()}>重新开始验收</button>:
          <button className={css.primary} disabled={!report||!consent||busy} onClick={()=>measure(true)}>确认联网实测</button>}</div>
    </section>
    <section className={css.card}><h2><ClipboardCheck />本人核对</h2>
      <p>在{vm?"客机终端":"专用入口"}使用 Claude Code 的 /status 核对认证方式。请勿粘贴任何账号或密钥。</p>
      {instructions.map(text=><label key={text} className={css.check}>
        <input type="checkbox" disabled={!report} checked={manual.includes(text)}
          onChange={e=>setManual(e.target.checked?[...manual,text]:manual.filter(t=>t!==text))}/>{text}</label>)}
      <h3>{phase==="before"?"计划使用":"本人核对的"}认证方式</h3>
      {["订阅登录","API 或云服务","其他或不确定"].map(text=><label className={css.check} key={text}>
        <input type="radio" disabled={!report} name="method" checked={method===text} onChange={()=>setMethod(text)}/>{text}</label>)}
      <p>{method && method!=="订阅登录"?"请核对服务提供方、授权和计费方式，再决定是否继续。":"手动勾选不代表系统已验证账号、额度或风控结果。"}</p>
      <h3>下一步</h3><p>{phase==="before"?"先处理未通过或无法确认的项目。本人完成登录后，切换到「登录后」重新验收。":"核对两端身份和认证方式。环境变化后重新检查，遇到异常请暂停使用。"}</p>
      <Link className={css.link} to={vm?"/instances/"+name:"/local"}>{vm?"返回实例详情":"返回主机隔离"}</Link>
    </section></aside></div>
  </main>;
}
