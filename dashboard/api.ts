export const mode = document.querySelector<HTMLMetaElement>('meta[name="panel-mode"]')?.content;
const element = document.querySelector<HTMLMetaElement>('meta[name="control-token"]');
const nonce = element?.content ?? "";
element?.remove();
const storageKey = mode === "console" ? "asvm_setup_write_token" : "sandbox_panel_write_token";

function consumeToken() {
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
  writeToken = "";
  try { sessionStorage.removeItem(storageKey); } catch {}
}

function evidenceChannel({kind, name, env}: {kind?: string; name?: string; env?: string}) {
  try {
    return new BroadcastChannel("asvm-accept-" + (env ? "vm" : kind ?? "host") + "-" + (env || name));
  } catch { /* Focus and expiry checks still work when storage is restricted. */ }
}

async function post<T>(path: string, signal?: AbortSignal, body?: object, write = false): Promise<T> {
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
  if (body && ((path === "/api/ready" && payload.pairing === "failed") ||
      (path === "/api/local/verify" && payload.online === false) ||
      (path === "/api/accept/test" && payload.items.some((i: {state:string}) => i.state === "fail")) ||
      (path.startsWith("/api/panel/") && (payload.status === "fail" || payload.webrtc?.state === "fail")))) {
    // Send only a wake-up. Each tab asks the server about its own ticket.
    const channel = evidenceChannel(body);
    channel?.postMessage(null);
    channel?.close();
  }
  return payload;
}

export function api<T>(path: string, body: object = {}, signal?: AbortSignal) {
  return post<T>("/api/" + path, signal, body);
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

export function panelRequest(path: string, env: string, signal: AbortSignal, write: boolean) {
  return mode === "console"
    ? api("panel/" + path.slice("/api/".length), {env}, signal)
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
  pairing: "ready" | "pending" | "failed" | "unverified";
  can_pair: boolean;
  managed?: boolean;
}
// Never infer which legacy VM to operate from the ordering of the discovery result.
export function currentVM(items: Instance[], chosen:string) {
  return items.length === 1 ? items[0] : items.find(item=>item.env===chosen);
}

export interface Progress extends Omit<Instance, "can_pair"> {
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
  pairing: Instance["pairing"];
}

export function summaryPairing(summary: Summary | undefined, disabled: boolean): Instance["pairing"] {
  return !disabled && !summary?.expired && summary?.vm === "Running" && !summary.external_lock && summary.operation?.state !== "running"
    ? summary.pairing ?? "unverified" : "unverified";
}

export interface PairingState {
  item?: Instance;
  checking: boolean;
  error: string;
  canVerify: boolean;
  verify: () => Promise<void>;
}
