import {createSimulation} from "./simulation.js";

export const mode = document.querySelector<HTMLMetaElement>('meta[name="panel-mode"]')?.content;
export let simulation = mode==="simulation" ? createSimulation() : undefined;
export function resetSimulation() {
  if (!simulation) return;
  simulation.dispose();
  simulation = createSimulation();
}
const element = simulation ? null : document.querySelector<HTMLMetaElement>('meta[name="control-token"]');
const nonce = element?.content ?? "";
element?.remove();
const storageKey = mode === "console" ? "asvm_setup_write_token" : "sandbox_panel_write_token";

function consumeToken() {
  if (simulation) return "";
  const launch = new URLSearchParams(location.hash.slice(1)).get("write");
  if (launch !== null) history.replaceState(null, "", location.pathname);
  if (mode !== "control" && mode !== "console") return "";
  if (launch !== null) {
    if (!/^[\w-]{43}$/.test(launch)) return "";
    try { sessionStorage.setItem(storageKey, launch); } catch {}
    return launch;
  }
  try { return sessionStorage.getItem(storageKey) ?? ""; } catch { return ""; }
}

export let writeToken = consumeToken();
export function forgetToken() {
  if (simulation) return;
  writeToken = "";
  try { sessionStorage.removeItem(storageKey); } catch {}
}

export function evidenceChannel({kind, name, env}: {kind?: string; name?: string; env?: string}) {
  if (simulation) return null;
  try {
    return new BroadcastChannel("asvm-accept-" + (env ? "vm" : kind ?? "host") + "-" + (env || name));
  } catch { /* Focus and expiry checks still work when storage is restricted. */ }
}

async function post<T>(path: string, signal?: AbortSignal, body?: object, write = false, sender?: BroadcastChannel | null): Promise<T> {
  if (simulation) return simulation.post(path,body,signal);
  const headers: Record<string, string> = { "X-Panel-Nonce": nonce };
  if (body) headers["Content-Type"] = "application/json";
  if (write || body) headers["X-Panel-Write-Token"] = writeToken;
  const response = await fetch(path, {
    method: "POST", headers, body: JSON.stringify(body), signal,
    cache: "no-store", credentials: "omit", redirect: "error",
  }).catch(() => { throw new Error("无法连接本机服务，请运行 asvm 重新打开控制台。"); });
  const payload = await response.json().catch(() => { throw new Error("本机服务返回了无效响应。"); });
  if (!response.ok) {
    throw Object.assign(new Error(payload?.error || "暂时无法完成操作。"), {status: response.status, payload});
  }
  if (body && ((path === "/api/ready" && payload.readiness === "failed") ||
      (path === "/api/local/verify" && payload.online === false) ||
      (path === "/api/accept/test" && payload.items.some((i: {state:string}) => i.state === "fail")) ||
      (path.startsWith("/api/panel/") && (payload.status === "fail" || payload.webrtc?.state === "fail")))) {
    // Send only a wake-up. Each tab asks the server about its own ticket.
    // BroadcastChannel excludes only the sending object, not other objects in the same tab.
    const channel = sender || evidenceChannel(body);
    channel?.postMessage(path.startsWith("/api/panel/firefox-") ? "firefox" : null);
    if (!sender) channel?.close();
  }
  return payload;
}

export function api<T>(path: string, body: object = {}, signal?: AbortSignal, sender?: BroadcastChannel | null) {
  return post<T>("/api/" + path, signal, body, false, sender);
}

export function watchAcceptance(subject: object, expires: number, invalidate: (message: string) => void) {
  const controller = new AbortController();
  const {signal} = controller;
  let checking = false, recheck = false;
  const channel = evidenceChannel(subject);
  function expire(message = "检测结果已过期或环境已变化，请重新检测。") {
    if (signal.aborted) return;
    stop();
    invalidate(message);
  }
  async function validate() {
    if (Date.now() >= expires) return expire();
    if (checking || signal.aborted) return;
    checking = true;
    try {
      const result = await api<{current:boolean}>("accept/current", subject, signal);
      if (Date.now() >= expires || result.current !== true) expire();
    } catch (error) {
      expire((error as Error).message);
    } finally {
      checking = false;
      if (recheck) {
        recheck = false;
        void validate();
      }
    }
  }
  const deadline = window.setTimeout(() => expire(), Math.max(0, expires - Date.now()));
  const timer = window.setInterval(validate, 15000);
  window.addEventListener("focus", validate);
  if (channel) channel.onmessage = () => {
    if (checking) recheck = true;
    else void validate();
  };
  void validate();
  function stop() {
    controller.abort();
    channel?.close();
    window.clearTimeout(deadline);
    window.clearInterval(timer);
    window.removeEventListener("focus", validate);
  }
  return stop;
}

export function panelRequest(path: string, env: string, signal: AbortSignal, write: boolean, sender?: BroadcastChannel | null) {
  return mode === "console" || simulation
    ? api("panel/" + path.slice("/api/".length), {env}, signal, sender)
    : post(path, signal, undefined, write);
}

export type DeploymentState = "idle" | "running" | "failed" | "complete" | "action_required";
interface Verification {
  checked_at?: string;
  expired?: boolean;
}
export interface Instance extends Verification {
  record_error?: boolean;
  control_blocked?: boolean;
  error?: string;
  env: string;
  state: DeploymentState;
  deployed: boolean;
  login: "ready" | "pending" | "unverified";
  readiness: "ready" | "failed" | "unverified";
  managed?: boolean;
  deployed_version?: string;
  verified_at?: string;
}
// Never infer which legacy VM to operate from the ordering of the discovery result.
export function currentVM(items: Instance[], chosen:string) {
  return items.length === 1 ? items[0] : items.find(item=>item.env===chosen);
}

export interface Progress extends Instance {
  steps: {id: string; label: string; state: DeploymentState | "pending" | "skipped"; message: string}[];
  error: string;
}
export const stages = {
  idle: "未开始", pending: "待执行", running: "进行中", complete: "已完成",
  skipped: "已跳过", failed: "失败", action_required: "需你操作",
};
export async function instances(signal: AbortSignal) {
  const result = await api<{instances: Instance[]}>("instances", {}, signal);
  if (!Array.isArray(result?.instances)) throw new Error("无法读取本机 VM 信息，请重试。");
  return result.instances;
}

export interface Summary extends Verification {
  vm: "Running" | "Stopped" | "Broken" | "unknown";
  external_lock: boolean;
  operation: null | {state: "running" | "failed" | "succeeded"; action: "vm_start" | "vm_stop"; error: string};
  readiness: Instance["readiness"];
}

export function summaryReadiness(summary: Summary | undefined, disabled: boolean): Instance["readiness"] {
  return !disabled && !summary?.expired && summary?.vm === "Running" && !summary.external_lock && summary.operation?.state !== "running"
    ? summary.readiness ?? "unverified" : "unverified";
}
