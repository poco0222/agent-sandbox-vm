import {GlassPopover, GlassPopoverContent, GlassPopoverTrigger, GlassPopoverTitle} from "./liquid-glass/glass-popover";
import {GlassButton} from "./liquid-glass/glass-button";
import "./utilities.css";
import {setGlassTempo} from "./liquid-glass/engine";
import {Checkup, Acceptance} from "./Care";
import Maintenance from "./Maintenance";
import { useEffect, useState } from "react";
import { createRoot } from "react-dom/client";
import { HashRouter, Link, MemoryRouter, Navigate, Route, Routes, useLocation, useNavigate, useParams } from "react-router";
import { ArrowLeft, Plus, Box, Monitor, RefreshCw, Terminal, Ellipsis } from "lucide-react";
import { instances, mode, stages, writeToken, currentVM, resetSimulation, simulation, type Instance } from "./api";
import {demoEnv} from "./simulation.js";
import Dashboard from "./Dashboard.jsx";
import Deployment from "./Deployment";
import Local, {EnvironmentCards} from "./Local";
import {NavigationGlass} from "./Glass";
import {GlassLens} from "./liquid-glass/glass-lens";
import css from "./Console.module.css";

function vmCard(vm:Instance) {
  const broken = vm.record_error || vm.control_blocked;
  const removed = !vm.deployed && vm.state==="complete";
  const running = vm.state==="running";
  const incomplete = !running && (vm.state==="failed" || vm.state==="action_required" || (!vm.deployed && !removed));
  const status = broken ? "记录异常" : removed ? "入口已移除" : running ? "部署中" :
    vm.rebind_error ? "首跳未更换" : incomplete ? stages[vm.state] : vm.readiness==="failed" ? "核验未通过" : "已配置";
  const attention = !!(broken || incomplete || vm.rebind_error || vm.readiness==="failed");
  const tone = broken ? "error" : removed || running ? "retired" : attention ? "attention" : "ready";
  const summary = broken ? "查看异常说明，保留已有配置和数据" : removed ? "保留磁盘和配置，可从维护恢复入口" :
    running ? "部署在后台进行，切换环境不会中断任务" : incomplete ? "核对上次进度后继续部署" : "查看本地状态、连接和启动条件";
  return {host:{name:vm.env,kind:"vm",running},meta:{title:vm.env,kindLabel:vm.managed ? "受管 VM" : "VM",
    readonly:false,isDefault:false,status,tone,attention,summary,actionLabel:running ? "查看进度" : "查看详情"}} as const;
}

function Workspace({env,deploy}:{env?:string;deploy:boolean}) {
  const [items,setItems] = useState<Instance[]>();
  const [error,setError] = useState("");
  const [revision,reload] = useState(0);
  const [locked,lock] = useState(false);
  const {state} = useLocation();
  const target = env || state?.deployed;
  const navigate = useNavigate();
  const [chosen,choose] = useState(() => {
    if (simulation) return "";
    try { return sessionStorage.getItem("asvm_current_vm") || ""; } catch { return ""; }
  });
  const refresh = () => reload(n=>n+1);
  useEffect(()=>{
    const controller = new AbortController();
    const {signal} = controller;
    let timer:number;
    async function load() {
      try {
        const result = await instances(signal);
        if (signal.aborted) return;
        if (target && result.some(vm=>vm.env===target)) remember(target);
        setError("");
        setItems(result);
        if (result.some(vm=>vm.state==="running")) timer=window.setTimeout(load,2000);
      } catch(e) {
        if (!signal.aborted) {
          setError((e as Error).message);
          timer=window.setTimeout(load,4000);
        }
      }
    }
    load();
    if (!simulation) window.addEventListener("focus",refresh);
    return ()=>{
      controller.abort();
      clearTimeout(timer);
      window.removeEventListener("focus",refresh);
    };
  },[target,deploy,revision,state]);
  function remember(name:string) {
    if (simulation) return;
    try { sessionStorage.setItem("asvm_current_vm",name); } catch { /* Use the current view. */ }
    choose(name);
  }
  function select(name:string) {
    if (locked) return;
    remember(name);
    navigate("/",{replace:true,state:{deployed:name}});
    window.scrollTo(0,0);
  }
  if (!items) return <main className={"wrap "+css.center}>
    {error ? <><p role="alert">{error}</p><GlassButton tint={.82} className="quiet" onClick={refresh}><RefreshCw/>重试</GlassButton></>
      : <p role="status">正在查找本机 VM…</p>}
  </main>;
  const item = target ? items.find(vm=>vm.env===target) : currentVM(items, state?.choose ? "" : chosen);
  const running = items.find(vm=>vm.state==="running");
  const creating = deploy && !env || !items.length && !target;
  const blocked = !!error || !!running && (creating || running.env!==item?.env);
  const options = {names:items.map(vm=>vm.env),blocked,onBusy:lock};
  const managed = item?.managed && !item.record_error && !item.control_blocked && item.state!=="running";
  const maintenance = item && managed && !simulation && !blocked &&
    <Maintenance kind="vm" name={item.env} refresh={refresh}/>;
  const missing = target && !item && !deploy;
  return <>
    {!simulation && (items.length>0 || error || missing) && <div className={"wrap "+css.vmDeck}>
      {error && <p className="incident" role="alert">{error}<button onClick={refresh}>重试</button></p>}
      {missing && <p role="alert">未找到指定的 VM，请返回选择其他环境。<Link className={css.link} to="/" state={{choose:true}}>返回环境</Link></p>}
      {creating ? <button className={css.link} disabled={locked} onClick={()=>navigate("/",{replace:true,
        state:state?.back ? {deployed:state.back} : {choose:true}})}><ArrowLeft/>返回 {state?.back || "VM 环境"}</button> :
        <div className={css.vmTools}>
          <strong>VM 环境</strong>
          <GlassButton tint={.82} className="quiet" disabled={locked || !!running || !!error}
            onClick={()=>navigate("/deploy",{state:{back:item?.env}})}><Plus/>另名新建</GlassButton>
        </div>}
      {running && <p role="status">{running.env} 正在部署，完成后可新建和操作其他 VM。
        {blocked && <button className={css.link} disabled={locked} onClick={()=>select(running.env)}>查看部署进度</button>}</p>}
      {!creating && items.length>1 && <EnvironmentCards label="VM 环境" cards={items.map(vmCard)}
        current={item?.env} disabled={locked} onSelect={select}/>}
    </div>}
    {creating || deploy ? <Deployment {...options} env={env}/> : !item ? null :
      item.control_blocked || (!item.deployed && (item.record_error || item.state==="complete")) ?
      <main className={"wrap "+css.center}>
        <h1>{item.env} · {item.control_blocked || item.record_error ? "无法读取 VM 状态" : "VM 入口已移除"}</h1>
        <p>{item.error || (item.control_blocked || item.record_error ? "请检查部署记录与目录权限，现有数据会保留。" : "磁盘和配置仍然保留，可通过维护恢复入口。")}</p>
        <div className={css.buttons}>
          <GlassButton tint={.82} className="quiet" onClick={refresh}><RefreshCw/>重新检查</GlassButton>
          {maintenance}
        </div>
      </main> : !item.deployed || item.state==="running" ? <>
        <Deployment {...options} env={item.env} follow={item.state==="running"}/>
        {maintenance && <div className={"wrap "+css.footLinks}>{maintenance}</div>}
      </> : <Dashboard key={item.env} env={item.env} item={item} refreshInstances={refresh} onBusy={lock} blocked={blocked}/>}
  </>;
}

function Console() {
  const {env,kind} = useParams();
  const {pathname} = useLocation();
  const deploy = pathname.toLowerCase().startsWith("/deploy");
  const local = /^\/local\/?$/i.test(pathname);
  const checkup = /^\/checkup\/?$/i.test(pathname);
  const onHost = checkup || local || kind==="host";
  const current = checkup ? "缓存与备份" : kind==="host" ? "环境检查" : local ? "主机环境" : deploy ? "部署 VM 环境" : env || "VM 环境";
  useEffect(() => {
    document.title = current + " · Sandbox VM";
    window.scrollTo(0,0);
  }, [current]);
  if (env && (!/^[a-z][a-z0-9]*(-[a-z0-9]+)*$/.test(env) || env.length > 32 || env === "example")) return <Navigate replace to="/" />;
  return <>
    <header className="appbar">
      <nav className={"wrap bar-inner " + css.nav} aria-label="主导航" data-glass-host="">
        <NavigationGlass/>
        <Link to="/" className="brand"><svg viewBox="0 0 36 36" fill="currentColor" aria-hidden="true">
            <path d="M18 0 34 8.5 18 17 2 8.5Z M1 11l15.5 8.3V36L1 27.5Z"/>
            <path d="m19.5 19.3 15.5-8.3v7.2l-9 4.9v2.8l9-4.9v6.5L19.5 36Z"/>
          </svg><b>Sandbox VM</b></Link>
        <div className={css.tabs}>
          <Link to="/" aria-current={!onHost ? "page" : undefined}>{!onHost && <i data-glass-highlight="" aria-hidden="true"/>}<Box/>VM 环境</Link>
          <Link to="/local" aria-current={onHost ? "page" : undefined}>{onHost && <i data-glass-highlight="" aria-hidden="true"/>}<Monitor/>主机环境</Link>
          <GlassLens value={Number(onHost)}/>
        </div>
        {writeToken && <GlassPopover key={pathname}>
          <GlassPopoverTrigger className={css.more} aria-label="更多工具"><Ellipsis aria-hidden="true"/></GlassPopoverTrigger>
          <GlassPopoverContent over="edge" align="end" className={css.tools}>
            <GlassPopoverTitle className="sr-only">更多工具</GlassPopoverTitle>
            <a className={css.link} href="/simulation" target="_blank" rel="noopener noreferrer">VM 模拟演练</a>
            <a className={css.link} href="/simulation#host" target="_blank" rel="noopener noreferrer">主机模拟演练</a>
            <Maintenance kind="project"/>
            <Link className={css.link} to="/checkup">缓存与备份</Link>
          </GlassPopoverContent>
        </GlassPopover>}
      </nav>
    </header>
    {!writeToken ? <main className="wrap"><p className="incident" role="alert"><Terminal />请运行 asvm 重新打开此页。</p></main>
      : checkup ? <Checkup />
      : kind && kind!=="vm" && env ? kind==="host" ? <main className="wrap">
          <div className="page-head"><h1>{env} · 环境检查</h1><Link className={css.link} to="/local" state={{host:env}}>返回环境</Link></div>
          <section className={css.card}><Acceptance key={kind+":"+env} name={env} kind={kind}/></section>
        </main> : <Navigate replace to="/" />
      : local ? <Local />
      : <Workspace key={!deploy && env ? env : "/"} env={env} deploy={deploy}/>}
  </>;
}

function Walkthrough({reset}:{reset:(dependencies?:boolean)=>void}) {
  const {pathname} = useLocation();
  const host = simulation!.host;
  const [scenario,select] = useState("");
  const home = pathname==="/" && simulation?.done();
  useEffect(()=>{ window.scrollTo(0,0); select(simulation!.fault); },[pathname]);
  return <>
    <header className={css.simulation} data-glass-skip="">
      <div className="wrap">
        <strong>{host ? "主机模拟演练" : "VM 模拟演练"}</strong>
        <span>仅用虚构数据，不联网，不改动本机。关闭此标签页返回控制台。</span>
        {host ? <button type="button" onClick={()=>reset(true)}>从准备依赖开始</button> : home && <select aria-label="模拟场景" value={scenario} onChange={event=>{
          simulation!.setFault(event.target.value);
          select(event.target.value);
        }}>
          <option value="">正常运行</option><option value="tunnel">隧道断开</option>
          <option value="exit">出口不匹配</option><option value="firefox">Firefox 异常</option>
        </select>}
        <button type="button" onClick={()=>reset()}>重新开始</button>
        <button type="button" onClick={()=>window.close()}>关闭演练</button>
      </div>
    </header>
    {host ? <Local/> : <Routes>
      <Route path="/" element={<Workspace key={scenario} deploy={false}/>}/>
      <Route path={"/deploy/"+demoEnv} element={<Deployment env={demoEnv}/>}/>
      <Route path="*" element={<Navigate replace to="/"/>}/>
    </Routes>}
  </>;
}

function Simulation() {
  const [round,setRound] = useState(0);
  return <MemoryRouter key={round}>
    <Walkthrough reset={dependencies=>{resetSimulation(simulation!.host,dependencies); setRound(n=>n+1); window.scrollTo(0,0);}}/>
  </MemoryRouter>;
}

setGlassTempo("quick");
const root = createRoot(document.getElementById("root")!);
if (simulation) {
  if (window.location.hash==="#host") resetSimulation(true);
  document.title = (simulation.host ? "主机模拟演练 · " : "VM 模拟演练 · ") + demoEnv;
  window.addEventListener("pagehide",()=>{ simulation?.dispose(); root.unmount(); },{once:true});
}
root.render(
  simulation ? <Simulation/> : mode === "console" ? <HashRouter><Routes>
    <Route path="/" element={<Console />} />
    <Route path="/checkup" element={<Console />} />
    <Route path="/accept/:kind/:env" element={<Console />} />
    <Route path="/local" element={<Console />} />
    <Route path="/instances/:env" element={<Console />} />
    <Route path="/deploy/:env?" element={<Console />} />
    <Route path="*" element={<Navigate replace to="/" />} />
  </Routes></HashRouter> : <Dashboard />
);
