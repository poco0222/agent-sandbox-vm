import { parseLanding, parseLandingInput } from "./landing.ts";

export function canDeploy(step:number, probe:{result?:unknown; checking?:boolean; failure?:string}) {
  return step === 3 && !!probe.result && !probe.checking && !probe.failure;
}

export async function deploymentRequest(fields: FormData) {
  const body: Record<string, unknown> = {env:String(fields.get("env") ?? "").trim(), mounts:[]};
  if (fields.has("first-link") || fields.has("first-file") || fields.has("first-protocol")) {
    await readNode(fields, body, "first_hop");
  } else {
    body.subscription = fields.get("subscription");
    body.node = fields.get("node");
    const file = String(fields.get("source-file") ?? "").trim();
    if (file) body.subscription_file = file;
  }
  await readNode(fields, body, "landing");
  return body;
}

async function readNode(fields: FormData, body: Record<string, unknown>, key: "first_hop" | "landing") {
  const prefix = key === "first_hop" ? "first-" : "";
  const get = (name:string) => fields.get(prefix + name);
  const value = (name:string) => String(get(name) ?? "").trim();
  const link = fields.get(prefix ? "first-link" : "landing-link");
  const file = fields.get(prefix ? "first-file" : "landing-file");
  if (typeof link === "string") {
    body[key] = parseLandingInput(link);
  } else if (file instanceof File) {
    if (!file.size || file.size > 48 * 1024) throw new Error("请选择不超过 48 KB 的单节点配置文件。");
    let content:string;
    try { content = await file.text(); }
    catch { throw new Error("无法读取选中的单节点配置文件。"); }
    if (/^\s*\[Interface\]/.test(content)) body[key] = parseLanding(content);
    else body[key + "_import"] = content;
  } else {
    const type = value("protocol");
    const landing: Record<string, unknown> = {type, server:value("server"), port:Number(value("port"))};
    for (const key of ["username","password","uuid","cipher","ip","private-key","public-key","pre-shared-key"]) {
      if (get(key)) landing[key] = get(key);
    }
    if (["http","socks5","vless","vmess"].includes(type)) landing.tls = get("tls") !== null;
    if (type==="vless" && value("pbk")) {
      landing.tls = true;
      landing["reality-opts"] = {"public-key":value("pbk"),"short-id":value("sid")};
      landing["client-fingerprint"] = "chrome";
      if (get("vision") !== null) landing.flow = "xtls-rprx-vision";
    }
    if (value("sni")) landing[["vmess","vless"].includes(type) ? "servername" : "sni"] = value("sni");
    if (type === "vmess") Object.assign(landing, {alterId:0, cipher:"auto"});
    body[key] = landing;
  }
}

// Only a complete, non-disruptive plan can advance from preflight without another click.
export function vmAction(plan: {
  ticket:string; summary:string; mounts:string[]; host_port:number;
  ports:{SSH_LOCAL_PORT:number; ORCA_PORT:number; BROWSER_VNC_PORT:number};
  requires_maintenance:boolean; host_maintenance:boolean; vm_maintenance:boolean;
}) {
  if (!plan.ticket || !Array.isArray(plan.mounts) || !plan.summary || !plan.host_port ||
      !plan.ports?.SSH_LOCAL_PORT || !plan.ports.ORCA_PORT || !plan.ports.BROWSER_VNC_PORT ||
      typeof plan.host_maintenance !== "boolean" || typeof plan.vm_maintenance !== "boolean" ||
      plan.requires_maintenance !== (plan.host_maintenance || plan.vm_maintenance))
    throw new Error("预检信息不完整，请重试。");
  return plan.requires_maintenance ? "maintenance" : "deploy";
}

export function hostAction(plan: {action:string; maintenance:boolean; ticket?:string; package?:string}) {
  if (plan.action === "reload" && !plan.ticket) return "reload";
  if (plan.ticket) {
    if (plan.action === "install" && plan.package && plan.maintenance === false) return "install";
    if (!plan.package && plan.maintenance === true && plan.action === "listener") return "maintenance";
    if (!plan.package && plan.maintenance === false && plan.action === "publish") return "deploy";
  }
  throw new Error("主机预检信息不完整，请重试。");
}
