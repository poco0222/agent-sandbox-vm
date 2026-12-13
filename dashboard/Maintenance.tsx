import {useEffect, useState} from "react";
import {GlassDialog, GlassDialogContent, GlassDialogTitle, GlassDialogDescription, GlassDialogClose, GlassDialogTrigger, GlassDialogFooter} from "./liquid-glass/glass-dialog";
import {GlassButton} from "./liquid-glass/glass-button";
import {RefreshCw} from "lucide-react";
import {api} from "./api";
import css from "./Console.module.css";

interface Preview {ticket:string; changes:string[]}
type Kind = "project" | "host" | "vm";
export default function Maintenance({kind, name="", refresh}: {kind:Kind; name?:string; refresh?:()=>void}) {
  const [busy, setBusy] = useState(false);
  const [plan, setPlan] = useState<Preview>();
  const [remove, setRemove] = useState(false);
  const [message, setMessage] = useState("");
  const [version, setVersion] = useState<string|null>();
  const project = kind === "project";
  useEffect(()=>{
    if (project) api<{version:string|null}>("version").then(data=>setVersion(data.version)).catch(()=>setVersion(undefined));
  },[project]);
  async function preview(removing:boolean) {
    setBusy(true); setRemove(removing); setPlan(undefined); setMessage("");
    try {
      const result = await api<Preview>("maintenance/preview",{kind,name,remove:removing});
      if (!result.changes.length) setMessage(removing ? "没有需要移除的入口。" : project ? "已是最新版本。" : "已与当前版本一致，无需维护。");
      else setPlan(result);
    } catch(e) { setMessage((e as Error).message); }
    finally {setBusy(false);}
  }
  async function confirm() {
    if (!plan || busy) return;
    setBusy(true);
    try {
      await api("maintenance/apply",{ticket:plan.ticket,confirmed:true});
      setMessage(project ? "升级完成。请运行 asvm 重新打开控制台。" : remove ? "已卸载入口。需要时可从此处修复。" : "更新与修复完成。");
      refresh?.();
    } catch(e) { setMessage((e as Error).message); }
    finally {setBusy(false); setPlan(undefined);}
  }
  return <GlassDialog alert dismissible={!busy} onOpenChange={open=>{
    if (open) { setMessage(""); setPlan(undefined); }
  }}>
    <GlassDialogTrigger asChild>
      <button type="button" className={css.link}>{project && <RefreshCw aria-hidden="true"/>}{project ? "项目更新" : "维护"}</button>
    </GlassDialogTrigger>
    <GlassDialogContent className="panel-dialog" tint={.92}>
      <GlassDialogTitle>{project ? "项目更新" : name+" · 环境维护"}</GlassDialogTitle>
      <div className={css.dialogBody}>
        <GlassDialogDescription>{project ? version === null ? "源码工作区由开发者维护。请从正式版 asvm 检查更新。" :
        "当前版本 "+(version || "读取中")+"。检查时访问 GitHub Releases，升级只替换控制台，不改动已有环境。" :
        kind === "host" ? "请先退出专用 Chrome。仅维护命令和应用入口，保留账号、浏览器数据、监听与配置、运行版本和备份。" :
        "请先停止 VM。仅维护宿主控制脚本、面板与启动服务。保留实例磁盘、账号凭据、配对工具、配置与部署记录。"}</GlassDialogDescription>
        <div role="status">{busy ? "正在处理…" : message}</div>
        {plan && <div className={css.maintenance} data-required={remove}>
          <strong>{remove ? "将卸载以下入口，保留上述数据" : "待应用的变更"}</strong>
          <ul>{plan.changes.map(line=><li key={line}>{line}</li>)}</ul>
        </div>}
      </div>
      <GlassDialogFooter>
        <GlassDialogClose disabled={busy}>{plan ? "取消" : "关闭"}</GlassDialogClose>
        {!plan && !project && <GlassButton size="lg" className="quiet" disabled={busy} onClick={()=>preview(true)}>预览卸载</GlassButton>}
        {plan ? <GlassButton material="tinted" size="lg" pull={false} disabled={busy} className={remove?css.danger:css.primary} onClick={confirm}>
          {remove ? "确认卸载" : project ? "确认升级" : "确认更新与修复"}</GlassButton> :
          (!project || version) && <GlassButton material="tinted" size="lg" disabled={busy} className={css.primary} onClick={()=>preview(false)}>
            {project ? "检查新版本" : "预览更新与修复"}</GlassButton>}
      </GlassDialogFooter>
    </GlassDialogContent>
  </GlassDialog>;
}
