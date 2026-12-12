import {Checkup, Acceptance} from "./Care";
import Maintenance from "./Maintenance";
import { useEffect, useRef, useState } from "react";
import { createRoot } from "react-dom/client";
import { HashRouter, Link, Navigate, Route, Routes, useLocation, useParams } from "react-router";
import { Box, ChevronRight, Layers, Link2, Monitor, Plus, Power, RefreshCw, Server, Terminal } from "lucide-react";
import { api, instances, mode, stages, writeToken, summaryPairing, type Instance, type Summary, type PairingState } from "./api";
import { label } from "./panel.js";
import Dashboard from "./Dashboard.jsx";
import Deployment from "./Deployment";
import Local, { LocalCard } from "./Local";
import css from "./Console.module.css";

const loginText = { ready: "已确认", pending: "待本人登录", unverified: "待本人确认" };
const pairingText = { ready: "核验就绪", pending: "待配对", failed: "核验未通过", unverified: "待配对或核验" };

// A slow or stalled summary request must not extend a successful verification.
function useVerification<T extends Instance | Summary>(item?: T) {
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

function InstanceRow({ item, revision, refresh }: {item: Instance; revision: number; refresh:()=>void}) {
  const { env, deployed, state } = item;
  const [latest, setSummary] = useState<Summary>();
  const summary = useVerification(latest);
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState("");
  const dialog = useRef<HTMLDialogElement>(null);
  const [controller] = useState(() => new AbortController());
  useEffect(() => () => controller.abort(), [controller]);
  const available = deployed && !item.control_blocked && state !== "running";
  useEffect(() => {
    setSummary(undefined);
    if (!available || submitting) return;
    const request = new AbortController();
    const {signal} = request;
    let timer: number;
    async function load() {
      try {
        const result = await api<Summary>("panel/summary", {env}, signal);
        if (signal.aborted) return;
        setSummary(result);
        const active = result.operation?.state === "running" || result.external_lock;
        timer = window.setTimeout(load, active ? 1500 : 5000);
      } catch {
        if (signal.aborted) return;
        setSummary({vm:"unknown", operation:null, external_lock:false, pairing:"unverified"});
        timer = window.setTimeout(load, 5000);
      }
    }
    load();
    return () => { request.abort(); clearTimeout(timer); };
  }, [env, available, revision, submitting]);

  const operation = summary?.operation;
  const busy = submitting || operation?.state === "running" || summary?.external_lock;
  const vm = available ? summary?.vm : undefined;
  const vmText = !available ? "—" : submitting ? "提交中" : busy
    ? operation?.state !== "running" ? "启停中" : operation.action === "vm_stop" ? "停止中" : "启动中"
    : vm ? {Running:"运行中", Stopped:"已停止", Broken:"异常", unknown:"未知"}[vm] : "读取中";
  const pairing = summaryPairing(summary, !available || submitting);
  const failed = operation?.state === "failed" && !busy;
  async function power(action: "start" | "stop") {
    if (busy || !available || vm !== (action === "start" ? "Stopped" : "Running")) return;
    setSubmitting(true);
    setError("");
    try {
      await api("panel/vm/" + action, {env}, controller.signal);
    } catch (e) {
      setError(label((e as Error).message));
    } finally {
      setSubmitting(false);
    }
  }
  const missing = item.managed && !deployed && state === "complete";
  const continuing = !item.record_error && !missing && (!deployed || state === "failed" || state === "action_required" || state === "running");
  return <tr>
    <th scope="row"><div className={css.name}><Box />{env}</div></th>
    <td><span className={css.status} data-state={busy ? "running" : vm}>{vmText}</span></td>
    <td><span data-state={state}>{item.control_blocked ? "部署状态无法核实" : item.record_error ? "部署记录无法读取" : missing ? "入口已移除或缺失" : deployed && state === "idle" ? "已有实例" : stages[state]}</span></td>
    <td>{deployed ? loginText[item.login] : "—"}</td>
    <td>{deployed ? <><span data-state={pairing}>{pairingText[pairing]}</span><br/><VerificationTime item={summary}/></> : "—"}</td>
    <td>
      <div className={css.buttons}>
        {!busy && (vm === "Running" || (!item.record_error && vm === "Stopped")) &&
          <button className={vm === "Stopped" ? "quiet" : "power"} onClick={() => vm === "Stopped" ? power("start") : dialog.current?.showModal()}>
            <Power />{vm === "Stopped" ? "启动 VM" : "停止 VM"}
          </button>}
        {!item.record_error && item.managed && state !== "running" && !busy && <Maintenance kind="vm" name={env} refresh={refresh} />}
        {continuing && <Link className={css.link} to={"/deploy/" + env} state={{follow:state === "running" ? env : ""}}>{state === "running" ? "查看进度" : "继续部署"}</Link>}
        {deployed && !item.record_error && <Link className={css.link} to={"/accept/vm/"+env}>验收</Link>}
        {available && <Link className={css.link} to={"/instances/" + env}>查看详情<ChevronRight /></Link>}
      </div>
      {item.record_error && <p className={css.error}>{item.error || "暂时无法读取部署进度，请稍后刷新。"}</p>}
      {(error || failed) && <p role="alert" className={css.error}>{error || label(operation?.error || "上次启停失败")}</p>}
      <dialog ref={dialog} className={css.dialog} aria-label={"确认停止 " + env}>
        <h2>停止 {env}？</h2>
        <p>将先切断反向隧道，并中断 Orca 与 Firefox 会话。</p>
        <div className={css.buttons}>
          <button className="quiet" onClick={() => dialog.current?.close()}>取消</button>
          <button className={css.danger} onClick={() => { dialog.current?.close(); power("stop"); }}>确认停止</button>
        </div>
      </dialog>
    </td>
  </tr>;
}

function Home() {
  const [items, setItems] = useState<Instance[]>();
  const [error, setError] = useState("");
  const [revision, setRevision] = useState(0);
  const [loading, setLoading] = useState(true);
  useEffect(() => {
    const controller = new AbortController();
    const {signal} = controller;
    let timer: number;
    async function load() {
      try {
        const result = await instances(signal);
        if (signal.aborted) return;
        setItems(result);
        setError("");
        if (result.some(i => i.state === "running")) timer = window.setTimeout(load, 2500);
      } catch (e) {
        if (!signal.aborted) setError((e as Error).message);
      } finally {
        if (!signal.aborted) setLoading(false);
      }
    }
    load();
    return () => { controller.abort(); clearTimeout(timer); };
  }, [revision]);
  const create = <Link className={css.primary} to="/deploy"><Plus />创建实例</Link>;
  return <main className="wrap">
    <div className="page-head">
      <div>
        <h1>实例管理</h1>
        <p className="health">{items ? `本机共 ${items.length} 个实例` : "本机实例"} · 列表仅查询本机状态，不检测公网出口</p>
      </div>
      <div className="page-actions">
        <Link className={css.link} to="/checkup">环境体检</Link>
        <Maintenance kind="project" />
        <button className="quiet" aria-busy={loading} disabled={loading} onClick={() => {setLoading(true); setRevision(r => r+1);}}>
          <RefreshCw />{loading ? "正在刷新…" : "刷新列表"}
        </button>
        {(items ? items.length > 0 : Boolean(error)) && create}
      </div>
    </div>
    {items && !items.length && <section className={css.card+" "+css.line}>
      <strong>首次使用</strong><span>先核对本机设置，无需订阅或清理原环境。</span>
      <Link className={css.link+" "+css.push} to="/checkup">开始体检<ChevronRight /></Link></section>}
    <LocalCard revision={revision} />
    {error && <p className="incident" role="alert">{error}</p>}
    {items && (items.length ? <div className={css.list}>
      <table aria-label="本机实例">
        <thead><tr>{["实例名称", "运行状态", "部署进度", "账号登录", "Orca 派单", "操作"].map(text => <th key={text}>{text}</th>)}</tr></thead>
        <tbody>{items.map(item => <InstanceRow key={item.env} item={item} revision={revision} refresh={()=>setRevision(n=>n+1)} />)}</tbody>
      </table>
    </div> : <div className={css.empty}>
      <Server /><h2>还没有实例</h2>
      <p>创建第一个 VM 后，就能在这里查看运行状态和部署进度。</p>
      {create}
    </div>)}
  </main>;
}

function Pairing({env, state}: {env: string; state: PairingState}) {
  const {checking, error, verify, canVerify} = state;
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
  return <section className={css.pairing} aria-label="账号与 Orca">
    <div className={css.line}>
      <Link2 /><strong>Orca 派单</strong><span role="status" data-state={pairing}>{checking ? "核验中…" : pairingText[pairing]}</span>
      <VerificationTime item={item}/>
      <Link className={css.link} to={"/accept/vm/"+env}>登录前后验收</Link>
      <strong>账号登录</strong>{item ? loginText[item.login] : "—"}
      <span className={css.push}>核验会检查服务和公网出口</span>
      <button id="ready" className="quiet" disabled={checking || !canVerify} onClick={verify}>
        {checking ? "正在核验…" : "核验 Orca 派单"}
      </button>
    </div>
    {item && <details open={pairing !== "ready"}>
      <summary>登录与配对说明{!item.can_pair && " · 此实例无配对脚本"}</summary>
      {item.managed && item.can_pair && <button className={css.link} disabled={!canVerify || checking} onClick={openPair}>在本机终端生成配对链接</button>}
      {notice && <p role="status">{notice}</p>}
      <p>请本人在客机中完成账号登录。{item.can_pair
        ? <>也可在本机终端运行 <code>~/DevTools/state/{env}-vm/pair-orca</code>，将配对链接添加到 Orca 的远程服务设置，以实例名保存。</>
        : "此实例未提供 pair-orca 脚本，请按原有方式在 Orca 中配对。"}
      </p>
    </details>}
    {error && <p role="alert" className={css.error}>{error}</p>}
  </section>;
}

function Console() {
  const {env,kind} = useParams();
  const {pathname} = useLocation();
  const deploy = pathname.toLowerCase().startsWith("/deploy");
  const local = /^\/local\/?$/i.test(pathname);
  const checkup = /^\/checkup\/?$/i.test(pathname);
  const current = checkup ? "环境体检" : kind ? "环境验收" : local ? "主机隔离" : deploy ? env ? "继续部署" : "创建实例" : env;
  useEffect(() => {
    document.title = (current || "实例管理") + " · Sandbox VM";
    window.scrollTo(0,0);
  }, [current]);
  if (env && (!/^[a-z][a-z0-9]*(-[a-z0-9]+)*$/.test(env) || env.length > 32 || env === "example")) return <Navigate replace to="/" />;
  return <>
    <header className="appbar">
      <nav className={"wrap bar-inner " + css.nav} aria-label="控制台导航">
        <Link to="/" className="brand"><Layers /><b>Sandbox VM</b></Link>
        <Link className="environment" aria-current={current ? undefined : "page"} to="/">实例管理</Link>
        {current && <><ChevronRight /><strong aria-current="page">{current}</strong></>}
        <span className={css.push}><Monitor />本机控制台</span>
      </nav>
    </header>
    {!writeToken ? <main className="wrap"><p className="incident" role="alert"><Terminal />请运行 asvm 重新打开此页。</p></main>
      : checkup ? <Checkup />
      : kind && env ? ["vm","host"].includes(kind) ? <Acceptance key={kind+":"+env} name={env} kind={kind}/> : <Navigate replace to="/" />
      : local ? <Local />
      : deploy ? <Deployment env={env} />
      : env ? <Dashboard key={env} env={env} Pairing={Pairing} />
      : <Home />}
  </>;
}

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
