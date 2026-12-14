import {GlassPopover, GlassPopoverContent, GlassPopoverTrigger, GlassPopoverTitle} from "./liquid-glass/glass-popover";
import {GlassButton} from "./liquid-glass/glass-button";
import "./utilities.css";
import {setGlassTempo} from "./liquid-glass/engine";
import {Checkup, Acceptance} from "./Care";
import Maintenance from "./Maintenance";
import { useEffect, useState } from "react";
import { createRoot } from "react-dom/client";
import { HashRouter, Link, MemoryRouter, Navigate, Route, Routes, useLocation, useNavigate, useParams } from "react-router";
import { ArrowRight, Box, Monitor, RefreshCw, Terminal, Ellipsis } from "lucide-react";
import { instances, mode, stages, writeToken, currentVM, resetSimulation, simulation, type Instance } from "./api";
import {demoEnv} from "./simulation.js";
import Dashboard from "./Dashboard.jsx";
import Deployment from "./Deployment";
import Local from "./Local";
import {NavigationGlass} from "./Glass";
import {GlassLens} from "./liquid-glass/glass-lens";
import css from "./Console.module.css";

function Workspace({env,deploy}:{env?:string;deploy:boolean}) {
  const [items,setItems] = useState<Instance[]>();
  const [error,setError] = useState("");
  const [revision,reload] = useState(0);
  const {state} = useLocation();
  const target = env || state?.deployed;
  const navigate = useNavigate();
  const [chosen,choose] = useState(() => {
    if (simulation) return "";
    try { return sessionStorage.getItem("asvm_current_vm") || ""; } catch { return ""; }
  });
  const refresh = () => { setItems(undefined); setError(""); reload(n=>n+1); };
  useEffect(()=>{
    if (deploy) { setItems(undefined); setError(""); return; }
    const controller = new AbortController();
    const {signal} = controller;
    instances(signal).then(result=>{
      if (signal.aborted) return;
      if (target) {
        if (!result.some(vm=>vm.env===target)) throw new Error("未找到指定的 VM，请刷新或返回选择其他环境。");
        remember(target);
      }
      setError("");
      setItems(result);
    }).catch(e=>{ if(!signal.aborted) setError(e.message); });
    return ()=>controller.abort();
  },[target,deploy,revision,state]);
  function remember(name:string) {
    if (simulation) return;
    try { sessionStorage.setItem("asvm_current_vm",name); } catch { /* Use the current view. */ }
    choose(name);
  }
  function select(name:string) {
    remember(name);
    navigate("/",{replace:true});
  }
  if (deploy) return <Deployment env={env}/>;
  if (error || !items || (target && !items.some(vm=>vm.env===target))) return <main className={"wrap "+css.center}>
    {error ? <><p role="alert">{error}</p><GlassButton tint={.82} className="quiet" onClick={refresh}><RefreshCw/>重试</GlassButton> <Link className={css.link} to="/" state={{choose:true}}>返回环境</Link></>
      : <p role="status">正在查找本机 VM…</p>}
  </main>;
  if (!items.length) return <Deployment/>;
  const item = currentVM(items, target || (state?.choose ? "" : chosen));
  if (!item) return <main className={"wrap "+css.center}>
    <h1>打开哪个 VM？</h1><p>本机有多个旧环境。只打开所选环境，其他环境保持原样。</p>
    <section className={css.card}>{items.map(vm=>
      <button key={vm.env} className={css.hostRow} onClick={()=>select(vm.env)}>
        <Box/><strong>{vm.env}</strong><span>{vm.record_error ? "记录异常" : vm.deployed && vm.state==="idle" ? "已配置" : stages[vm.state]}</span><ArrowRight/>
      </button>)}</section>
  </main>;
  const change = items.length > 1 && <Link className={css.link} to="/" state={{choose:true}}>切换已有环境</Link>;
  if (item.control_blocked || (!item.deployed && (item.record_error || item.state==="complete"))) {
    return <main className={"wrap "+css.center}>
      <h1>{item.env} · {item.control_blocked || item.record_error ? "无法读取 VM 状态" : "VM 入口已移除"}</h1>
      <p>{item.error || (item.control_blocked || item.record_error ? "请检查部署记录与目录权限，现有数据会保留。" : "磁盘和配置仍然保留，可通过维护恢复入口。")}</p>
      <div className={css.buttons}>{change}
        <GlassButton tint={.82} className="quiet" onClick={refresh}><RefreshCw/>重新检查</GlassButton>
        {!simulation && item.managed && !item.record_error && !item.control_blocked && <Maintenance kind="vm" name={item.env} refresh={refresh}/>}
      </div>
    </main>;
  }
  if (!item.deployed || item.state==="running") return <>
    <Deployment env={item.env} follow={item.state==="running"}/>
    <div className={"wrap "+css.footLinks}>{change}
      {!simulation && item.managed && !item.record_error && item.state!=="running" && <Maintenance kind="vm" name={item.env} refresh={refresh}/>}
    </div>
  </>;
  return <Dashboard key={item.env} env={item.env} item={item} refreshInstances={refresh} change={change}/>;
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
            <a className={css.link} href="/simulation" target="_blank" rel="noopener noreferrer">模拟演练</a>
            <Maintenance kind="project"/>
            <Link className={css.link} to="/checkup">缓存与备份</Link>
          </GlassPopoverContent>
        </GlassPopover>}
      </nav>
    </header>
    {!writeToken ? <main className="wrap"><p className="incident" role="alert"><Terminal />请运行 asvm 重新打开此页。</p></main>
      : checkup ? <Checkup />
      : kind && kind!=="vm" && env ? kind==="host" ? <main className="wrap">
          <div className="page-head"><h1>{env} · 环境检查</h1><Link className={css.link} to="/local">返回环境</Link></div>
          <section className={css.card}><Acceptance key={kind+":"+env} name={env} kind={kind}/></section>
        </main> : <Navigate replace to="/" />
      : local ? <Local />
      : <Workspace key={!deploy && env ? env : "/"} env={env} deploy={deploy}/>}
  </>;
}

function Walkthrough({reset}:{reset:()=>void}) {
  const {pathname} = useLocation();
  const [scenario,select] = useState("");
  const home = pathname==="/" && simulation?.done();
  useEffect(()=>{ window.scrollTo(0,0); select(simulation!.fault); },[pathname]);
  return <>
    <header className={css.simulation} data-glass-skip="">
      <div className="wrap">
        <strong>模拟演练</strong>
        <span>仅用虚构数据，不联网，不改动本机。关闭此标签页返回控制台。</span>
        {home && <select aria-label="模拟场景" value={scenario} onChange={event=>{
          simulation!.setFault(event.target.value);
          select(event.target.value);
        }}>
          <option value="">正常运行</option><option value="tunnel">隧道断开</option>
          <option value="exit">出口不匹配</option><option value="firefox">Firefox 异常</option>
        </select>}
        <button type="button" onClick={reset}>重新开始</button>
        <button type="button" onClick={()=>window.close()}>关闭演练</button>
      </div>
    </header>
    <Routes>
      <Route path="/" element={<Workspace key={scenario} deploy={false}/>}/>
      <Route path={"/deploy/"+demoEnv} element={<Deployment env={demoEnv}/>}/>
      <Route path="*" element={<Navigate replace to="/"/>}/>
    </Routes>
  </>;
}

function Simulation() {
  const [round,setRound] = useState(0);
  return <MemoryRouter key={round}>
    <Walkthrough reset={()=>{resetSimulation(); setRound(n=>n+1); window.scrollTo(0,0);}}/>
  </MemoryRouter>;
}

setGlassTempo("quick");
const root = createRoot(document.getElementById("root")!);
if (simulation) {
  document.title = "模拟演练 · " + demoEnv;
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
