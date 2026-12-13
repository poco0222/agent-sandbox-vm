import {GlassButton} from "./liquid-glass/glass-button";
import "./utilities.css";
import {setGlassTempo} from "./liquid-glass/engine";
import {Checkup, Acceptance} from "./Care";
import Maintenance from "./Maintenance";
import { useEffect, useState } from "react";
import { createRoot } from "react-dom/client";
import { HashRouter, Link, Navigate, Route, Routes, useLocation, useNavigate, useParams } from "react-router";
import { ArrowRight, Box, Monitor, Link2, RefreshCw, Terminal } from "lucide-react";
import { api, instances, mode, stages, writeToken, currentVM, type Instance, type PairingState } from "./api";
import Dashboard from "./Dashboard.jsx";
import Deployment from "./Deployment";
import Local from "./Local";
import {NavigationGlass} from "./Glass";
import {GlassLens} from "./liquid-glass/glass-lens";
import css from "./Console.module.css";

const loginText = { ready: "已登录", pending: "待登录", unverified: "无法验证" };
const pairingText = { ready: "核验就绪", pending: "待配对", failed: "核验未通过", unverified: "未核验" };

// A slow or stalled summary request must not extend a successful verification.
function useVerification(item?: Instance) {
  const deadline = item?.checked_at ? Date.parse(item.checked_at) + 180000 : 0;
  const [expiredAt, setExpiredAt] = useState(0);
  useEffect(() => {
    if (!deadline || deadline <= Date.now()) return;
    const timer = window.setTimeout(() => setExpiredAt(deadline), deadline - Date.now());
    return () => clearTimeout(timer);
  }, [deadline]);
  if (item?.checked_at && (!deadline || deadline <= Date.now() || deadline === expiredAt))
    return {...item, pairing:"unverified" as const, expired:true};
  return item;
}

function VerificationTime({item}:{item?:Pick<Instance,"checked_at"|"expired">}) {
  if (!item?.checked_at) return null;
  return <small>核验于 {new Date(item.checked_at).toLocaleTimeString()}{item.expired ? " · 已过期，请重新核验" : " · 3 分钟有效"}</small>;
}

function Workspace({env,deploy}:{env?:string;deploy:boolean}) {
  const [items,setItems] = useState<Instance[]>();
  const [error,setError] = useState("");
  const [revision,reload] = useState(0);
  const {state} = useLocation();
  const navigate = useNavigate();
  const [chosen,choose] = useState(() => {
    try { return sessionStorage.getItem("asvm_current_vm") || ""; } catch { return ""; }
  });
  const refresh = () => { setItems(undefined); setError(""); reload(n=>n+1); };
  useEffect(()=>{
    if (env) {setItems(undefined);return;}
    const controller = new AbortController();
    const {signal} = controller;
    instances(signal).then(result=>{
      if (!signal.aborted) setItems(result);
    }).catch(e=>{ if(!signal.aborted) setError(e.message); });
    return ()=>controller.abort();
  },[env,revision,state]);
  function select(name:string) {
    try { sessionStorage.setItem("asvm_current_vm",name); } catch { /* Use the current view. */ }
    choose(name);
    navigate("/",{replace:true});
  }
  if (env) return deploy ? <Deployment env={env}/> : <Dashboard key={"detail-"+env} env={env} Pairing={Pairing}/>;
  if (error || !items) return <main className={"wrap "+css.center}>
    {error ? <><p role="alert">{error}</p><GlassButton tint={.82} className="quiet" onClick={refresh}><RefreshCw/>重试</GlassButton></>
      : <p role="status">正在查找本机 VM…</p>}
  </main>;
  if (!items.length) return <Deployment/>;
  const item = currentVM(items, state?.choose ? "" : chosen);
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
        {item.managed && !item.record_error && !item.control_blocked && <Maintenance kind="vm" name={item.env} refresh={refresh}/>}
      </div>
    </main>;
  }
  if (!item.deployed || item.state==="running") return <>
    <Deployment env={item.env} follow={item.state==="running"}/>
    <div className={"wrap "+css.footLinks}>{change}
      {item.managed && !item.record_error && item.state!=="running" && <Maintenance kind="vm" name={item.env} refresh={refresh}/>}
    </div>
  </>;
  return <>
    <Dashboard key={item.env} env={item.env} Pairing={Pairing} home/>
    {change && <div className={"wrap "+css.footLinks}>{change}</div>}
  </>;
}

function Pairing({env, state, disabled}: {env: string; state: PairingState; disabled:boolean}) {
  const {checking, error, verify, canVerify} = state;
  const {pathname} = useLocation();
  const navigate = useNavigate();
  const item = useVerification(state.item);
  const [notice,setNotice] = useState("");
  async function openPair() {
    setNotice("正在打开终端…");
    try {
      await api("pair",{env,confirmed:true});
      setNotice("请在本机终端复制配对链接，添加到 Orca 的远程服务设置。");
    } catch(e) {setNotice((e as Error).message);}
  }
  const pairing = canVerify && item && !checking ? item.pairing : "unverified";
  return <section className={css.pairing} aria-label="连接与维护">
    {item && ["failed","action_required"].includes(item.state) && !item.record_error &&
      <p className="incident">上次初始化未完成。<Link className={css.link} to={"/deploy/"+env}>查看进度并继续 <ArrowRight/></Link></p>}
    <details open={pairing==="pending" || pairing==="failed" || item?.login==="pending"}>
      <summary><Link2/>Orca 与账号 <span data-state={pairing}>{checking ? "核验中…" : pairingText[pairing]}</span></summary>
      <div className={css.line}>
        <strong>账号登录</strong>{item ? loginText[item.login] : "—"}
        <VerificationTime item={item}/>
        <span className={css.push}>核验派单会检查公网出口</span>
        <GlassButton tint={.82} id="ready" className="quiet" disabled={disabled || checking || !canVerify} onClick={verify}>
          {checking ? "正在核验…" : "核验 Orca 派单"}
        </GlassButton>
      </div>
      {item?.managed && item.can_pair && <button className={css.link} disabled={disabled || !canVerify || checking} onClick={openPair}>在本机终端生成配对链接</button>}
      {notice && <p role="status">{notice}</p>}
      {item && <p>在客机中登录后，用 /status 查看账号和认证方式。{item.can_pair
        ? <>也可在本机终端运行 <code>~/DevTools/state/{env}-vm/pair-orca</code>，将配对链接添加到 Orca 的远程服务设置，以 {env} 保存。</>
        : "请按原有方式在 Orca 中配对。"}</p>}
    </details>
    {error && <p role="alert" className={css.error}>{error}</p>}
    <div className={css.footLinks}>
      {!pathname.startsWith("/instances/") && <Link className={css.link} to={"/instances/"+env}>VM 详情（可自动检测出口）</Link>}
      <Link className={css.link} to={"/deploy/"+env}>初始化记录</Link>
      {item?.managed && !item.record_error && item.state!=="running" &&
        <Maintenance kind="vm" name={env} refresh={()=>navigate("/",{replace:true,state:{reload:true}})}/>}
    </div>
  </section>;
}

function Console() {
  const {env,kind} = useParams();
  const {pathname} = useLocation();
  const deploy = pathname.toLowerCase().startsWith("/deploy");
  const local = /^\/local\/?$/i.test(pathname);
  const checkup = /^\/checkup\/?$/i.test(pathname);
  const onHost = checkup || local || kind==="host";
  const current = checkup ? "缓存与备份" : kind ? "环境检查" : local ? "主机环境" : deploy ? "部署 VM 环境" : env || "VM 环境";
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
        {writeToken && <Maintenance kind="project" />}
      </nav>
    </header>
    {!writeToken ? <main className="wrap"><p className="incident" role="alert"><Terminal />请运行 asvm 重新打开此页。</p></main>
      : checkup ? <Checkup />
      : kind && env ? ["vm","host"].includes(kind) ? <main className="wrap">
          <div className="page-head"><h1>{env} · 环境检查</h1><Link className={css.link} to={kind==="vm"?"/instances/"+env:"/local"}>返回环境</Link></div>
          <section className={css.card}><Acceptance key={kind+":"+env} name={env} kind={kind}/></section>
        </main> : <Navigate replace to="/" />
      : local ? <Local />
      : <Workspace env={env} deploy={deploy}/>}
  </>;
}

setGlassTempo("quick");
createRoot(document.getElementById("root")!).render(
  mode === "console" ? <HashRouter><Routes>
    <Route path="/" element={<Console />} />
    <Route path="/checkup" element={<Console />} />
    <Route path="/accept/:kind/:env" element={<Console />} />
    <Route path="/local" element={<Console />} />
    <Route path="/instances/:env" element={<Console />} />
    <Route path="/deploy/:env?" element={<Console />} />
    <Route path="*" element={<Navigate replace to="/" />} />
  </Routes></HashRouter> : <Dashboard />
);
