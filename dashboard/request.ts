import { parseLanding, parseLandingInput } from "./landing.ts";

export function suggestVM(names: string[]) {
  const used = new Set(names);
  let name = "sandbox";
  for (let n = 2; used.has(name); n++) name = "sandbox-" + n;
  return name;
}

export function vmNameError(name: string, names: string[]) {
  if (!name) return "请填写环境名称。";
  if (name.length > 32 || !/^[a-z][a-z0-9]*(-[a-z0-9]+)*$/.test(name) || name === "example")
    return "用小写字母开头，最多 32 位，短横线只能放在字母或数字之间。example 为保留名称。";
  return names.includes(name) ? "已有同名 VM，请换个名称，或返回原环境继续部署。" : "";
}

export function hostNameError(name:string, names:string[] = []) {
  if (names.includes(name)) return "已有同名主机环境，请换一个名称，或返回原环境继续部署。";
  if (["env","ny","kit","legacy","custom","installers","example"].includes(name))
    return "这个名称已保留，请换一个环境名称。";
  return vmNameError(name, []).replace("example 为保留名称。", "");
}

export function canDeploy(probe:{result?:{egress_ip:string;timezone:string}; checking?:boolean; failure?:string}) {
  return !!probe.result?.egress_ip && !!probe.result.timezone && !probe.checking && !probe.failure;
}

export function canRebind(vm:{state:string;deployed?:boolean;record_error?:boolean;control_blocked?:boolean;rebind_error?:string}) {
  const retry = !!vm.rebind_error && (vm.state==="failed" || vm.state==="action_required");
  return (vm.state==="complete" || retry) && vm.deployed===true && !vm.record_error && !vm.control_blocked;
}

export function vmStatusRequest(env:string, ticket?:string) {
  return ticket ? {env,ticket} : {env};
}

export function vmRetry(vm:Parameters<typeof canRebind>[0] & {retry?:"create"|"home"|"rebind"}) {
  if (vm.record_error || vm.control_blocked || vm.retry==="home") return;
  if (canRebind(vm)) return "rebind";
  if (vm.retry==="rebind") return;
  if (vm.state==="failed" || vm.state==="action_required") return vm.retry==="create" ? "create" : "resume";
}

export async function deploymentRequest(fields: FormData) {
  const body: Record<string, unknown> = {env:String(fields.get("env") ?? "").trim(), mounts:[]};
  if (fields.has("create")) body.create = fields.get("create") === "true";
  if (fields.has("rebind")) body.rebind = true;
  if (fields.has("first-link") || fields.has("first-file") || fields.has("first-protocol")) {
    await readNode(fields, body, "first_hop");
  } else if (fields.has("client")) {
    body.client = fields.get("client");
    body.node = fields.get("node");
  } else {
    body.subscription = fields.get("subscription");
    body.node = fields.get("node");
  }
  await readNode(fields, body, "landing");
  return body;
}

// Only build copyable rules from the local form. Never echo imported proxy data through an error.
export function ruleAddress(request: Record<string, unknown>) {
  const server = (request.landing as {server?:string} | undefined)?.server;
  if (server) return server;
  const file = String(request.landing_import ?? "");
  const matches = [...file.matchAll(/(?:^|[{,\s-])["']?server["']?\s*:\s*["']?([0-9]+(?:\.[0-9]+){3})["']?(?=\s|[,}\]]|$)/gm)];
  return matches.length===1 ? matches[0][1] : "";
}

export function nodeFileError(file:File) {
  if (!file.size) return "配置文件为空，请重新选择。";
  return file.size > 48 * 1024 ? "请选择不超过 48 KB 的单节点配置文件。" : "";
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
    const error = nodeFileError(file);
    if (error) throw new Error(error);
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
    if (type==="vless" && value("sid") && !value("pbk")) throw new Error("填写 Short ID 时，请同时填写 Reality 公钥。");
    if (type==="vless" && value("pbk")) {
      landing.tls = true;
      landing["reality-opts"] = {"public-key":value("pbk"),"short-id":value("sid")};
      landing["client-fingerprint"] = "chrome";
    }
    if (type==="vless" && landing.tls && get("vision") !== null) landing.flow = "xtls-rprx-vision";
    if (value("sni")) landing[["vmess","vless"].includes(type) ? "servername" : "sni"] = value("sni");
    if (type === "vmess") Object.assign(landing, {alterId:0, cipher:"auto"});
    body[key] = landing;
  }
}

// Only a complete, non-disruptive plan can advance from preflight without another click.
export function vmAction(plan: {
  ticket:string; summary:string; mounts:string[]; host_port:number;
  ports:{SSH_LOCAL_PORT:number; BROWSER_VNC_PORT:number};
  requires_maintenance:boolean; host_maintenance:boolean; vm_maintenance:boolean;
}) {
  if (!plan.ticket || !Array.isArray(plan.mounts) || !plan.summary || !plan.host_port ||
      !plan.ports?.SSH_LOCAL_PORT || !plan.ports.BROWSER_VNC_PORT ||
      typeof plan.host_maintenance !== "boolean" || typeof plan.vm_maintenance !== "boolean" ||
      plan.requires_maintenance !== (plan.host_maintenance || plan.vm_maintenance))
    throw new Error("预检信息不完整，请重试。");
  return plan.requires_maintenance ? "maintenance" : "deploy";
}

export function preferExisting(data:{listeners:unknown[]; notice:string}) {
  return data.listeners.length > 0 || !!data.notice;
}

export function shouldMeasure(host:boolean, explicit:boolean) {
  return !host || explicit;
}

// A reload plan keeps the instructions, but only a fresh probe describes the route.
export function routePrompt(selected:string, server:string, invalid?:string) {
  return !selected ? "等待选择首跳" : !server ? "等待填写出口 VPS" : invalid ? "请检查出口配置" : "尚未实测";
}

export function routeExit<T extends {egress_ip?:string}>(plan:(T & {action?:string}) | undefined, measured:T | undefined) {
  return plan?.action !== "reload" && plan?.egress_ip ? plan : measured;
}

export function hostAction(plan: {action:string; maintenance:boolean; ticket?:string; package?:string}) {
  if (plan.action === "reload" && !plan.ticket) return "reload";
  if (plan.ticket) {
    if (plan.action === "install" && plan.package && plan.maintenance === false) return "install";
    if (!plan.package && plan.maintenance === false && plan.action === "reserve") return "reserve";
    if (!plan.package && plan.maintenance === true && plan.action === "listener") return "maintenance";
    if (!plan.package && plan.maintenance === false && plan.action === "publish") return "deploy";
  }
  throw new Error("主机预检信息不完整，请重试。");
}
