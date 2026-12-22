import {useEffect, useState} from "react";
import type {AlertDialogController} from "@ui-sdk/react/alert-dialog";
import {GlassDialog, GlassDialogContent, GlassDialogTitle, GlassDialogDescription, GlassDialogClose, GlassDialogTrigger, GlassDialogFooter} from "./liquid-glass/glass-dialog";
import {GlassButton} from "./liquid-glass/glass-button";
import {RefreshCw, Wrench} from "lucide-react";
import {api} from "./api";
import css from "./Console.module.css";

interface Preview {ticket:string; changes:string[]; preserve?:string[]}
interface Host {entryVersion?:string; cliSource?:string; retired?:boolean; installHint?:string}
interface Locations {version:string|null; files:{label:string;path:string;state:string}[]}

function HostFiles({name,host}:{name:string;host:Host}) {
  const [info,setInfo] = useState<Locations>();
  const [error,setError] = useState("");
  useEffect(()=>{
    const controller = new AbortController();
    api<Locations>("maintenance/files",{name},controller.signal).then(setInfo)
      .catch(e=>{if (!controller.signal.aborted) setError(e.message);});
    return ()=>controller.abort();
  },[name]);
  return <div style={{overflowWrap:"anywhere"}}>
    <p>{host.cliSource || "CLI 未核对"}<br/>入口与工具路径 · {host.entryVersion || "待核对"}
      {info && <><br/>控制台 · {info.version || "源码工作区"}</>}</p>
    {host.installHint && <p>{host.installHint}</p>}
    {info ? <details>
      <summary>安装与文件位置</summary>
      <p>仅核对路径类型和归属。未发现的位置可能尚未创建。</p>
      <dl className={css.hostFiles}>{info.files.map(file=><div key={file.label}>
        <dt>{file.label} · {file.state}</dt><dd><code>{file.path}</code></dd>
      </div>)}</dl>
    </details> : <p role="status">{error || "正在核对本机文件位置…"}</p>}
  </div>;
}

type Kind = "project" | "host" | "vm";
export default function Maintenance({kind, name="", host, refresh, controller, disabled=false, running=false}: {disabled?:boolean; running?:boolean;kind:Kind; controller?:AlertDialogController; name?:string; host?:Host; refresh?:()=>void}) {
  const [opened,setOpened] = useState(false);
  const [busy, setBusy] = useState(false);
  const [applied,setApplied] = useState(false);
  const [plan, setPlan] = useState<Preview>();
  const [remove, setRemove] = useState(false);
  const [message, setMessage] = useState("");
  const [version, setVersion] = useState<string|null>();
  const [versionError,setVersionError] = useState("");
  const [attempt,retry] = useState(0);
  const project = kind === "project";
  useEffect(()=>{
    if (!project || !opened) return;
    const controller = new AbortController();
    const {signal} = controller;
    api<{version:string|null}>("version", {}, signal)
      .then(data=>{if (!signal.aborted) setVersion(data.version);})
      .catch(e=>{if (!signal.aborted) setVersionError(e.message);});
    return ()=>controller.abort();
  },[project,opened,attempt]);
  async function preview(removing:boolean) {
    if (busy || disabled || running) return;
    setBusy(true); setRemove(removing); setPlan(undefined); setMessage("");
    try {
      const result = await api<Preview>("maintenance/preview",{kind,name,remove:removing});
      if (!result.changes.length) setMessage(removing ? "没有需要移除的入口。" : project ? "已是最新版本。" : "已与当前版本一致，无需维护。");
      else setPlan(result);
    } catch(e) { setMessage((e as Error).message); }
    finally {setBusy(false);}
  }
  async function confirm() {
    if (!plan || busy || disabled || running) return;
    setBusy(true);
    try {
      await api("maintenance/apply",{ticket:plan.ticket,confirmed:true});
      setMessage(project ? "升级完成。请运行 asvm 重新打开控制台。" : host && remove ? "入口已移除，名称和端口仍保留，可离线恢复。" : remove ? "已卸载入口。需要时可从此处修复。" : "更新与修复完成。");
      setApplied(true);
    } catch(e) { setMessage((e as Error).message); }
    finally {setBusy(false); setPlan(undefined);}
  }
  return <GlassDialog alert controller={controller} dismissible={!busy} onOpenChange={open=>{
    setOpened(open);
    if (open) { setVersion(undefined); setVersionError(""); setMessage(""); setPlan(undefined); setApplied(false); }
    else if (applied) refresh?.();
  }}>
    {!(controller && project) && <GlassDialogTrigger asChild>
      <button type="button" disabled={disabled} className={css.link}>{project ? <RefreshCw aria-hidden="true"/> : <Wrench aria-hidden="true"/>}{project ? "项目更新" : host ? "维护与文件位置" : "维护"}</button>
    </GlassDialogTrigger>}
    <GlassDialogContent solid className={host ? "panel-dialog vm-dialog maintenance-dialog" : "panel-dialog"}>
      <GlassDialogTitle>{project ? "项目更新" : name+" · 环境维护"}</GlassDialogTitle>
      <div className={css.dialogBody} tabIndex={0}>
        <GlassDialogDescription>{project ? versionError ? "未能读取当前版本。" : version === null ? "源码工作区由开发者维护。请从正式版 asvm 检查更新。" :
        "当前版本 "+(version || "读取中")+"。检查时访问 GitHub Releases，升级只切换控制台版本，保留 CLI、环境入口和数据。" :
        kind === "host" ? "离线维护仅处理本环境的入口。请先退出专用 Chrome，移除前还需恢复系统链接。移除后可离线恢复。" :
        "仅维护宿主控制脚本、面板与启动服务。保留实例磁盘、账号凭据、配置与部署记录。"}</GlassDialogDescription>
        {versionError && <p role="alert" className={css.error}>{versionError}</p>}
        {opened && host && !plan && !applied && <HostFiles name={name} host={host}/>}
        <div role="status">{busy ? plan ? "正在应用变更…" : "正在核对维护内容…" : message || (running ? "VM 正在运行，请停止后再维护。" : disabled ? "请等待环境状态恢复后再操作。" : "")}</div>
        {plan && <div className={css.maintenance} data-required={remove}>
          <strong>{host ? (remove ? "移除入口（保留数据）" : "离线修复入口") : remove ? "将卸载以下入口，保留上述数据" : "待应用的变更"}</strong>
          <ul>{plan.changes.map(line=><li key={line}>{line}</li>)}</ul>
          {plan.preserve?.map(line=><p key={line}>{line}</p>)}
          {host && remove && <p>入口将归档，之后可在维护中离线恢复。名称与端口不会分给其他环境，不代表监听仍在运行。</p>}
        </div>}
      </div>
      <GlassDialogFooter>
        <GlassDialogClose disabled={busy}>{plan ? "取消" : "关闭"}</GlassDialogClose>
        {versionError && <GlassButton material="tinted" size="lg" className="quiet" onClick={()=>{setVersionError(""); retry(n=>n+1);}}>重新读取版本</GlassButton>}
        {!applied && !plan && !project && !host?.retired && <button type="button" className={css.previewRemoval} disabled={busy || disabled || running} onClick={()=>preview(true)}>{host ? "移除入口（保留数据）" : "预览卸载"}</button>}
        {plan ? <GlassButton material="tinted" size="lg" pull={false} disabled={busy || disabled || running} className={remove?css.danger:css.primary} onClick={confirm}>
          {host ? (remove ? "确认移除入口" : "确认离线修复") : remove ? "确认卸载" : project ? "确认升级" : "确认更新与修复"}</GlassButton> :
          !applied && (!project || version) && <GlassButton material="tinted" size="lg" disabled={busy || disabled || running} className={css.primary} onClick={()=>preview(false)}>
            {project ? "检查新版本" : host ? (host.retired ? "预览恢复入口" : "预览离线修复") : "预览更新与修复"}</GlassButton>}
      </GlassDialogFooter>
    </GlassDialogContent>
  </GlassDialog>;
}
