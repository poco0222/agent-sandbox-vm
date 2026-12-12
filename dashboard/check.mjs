// No DOM renderer, real instance, or network access required.
import assert from "node:assert/strict";
import { mock } from "node:test";
import { deploymentRequest } from "./request.ts";

const token = "x".repeat(43);
const storage = new Map();
globalThis.sessionStorage = {
  getItem: key => storage.get(key),
  setItem: (key, value) => storage.set(key, value),
};
globalThis.location = { pathname: "/", hash: "#write=" + token };
globalThis.history = {
  replaceState(_state, _title, url) {
    assert.equal(url, "/");
    location.hash = "";
  }
};
let mode = "console";
globalThis.document = {
  querySelector(name) {
    return {content: name.includes("panel-mode") ? mode : "nonce", remove() {}};
  }
};
const { createPanel } = await import("./panel.js");
assert.equal(location.hash, "");
assert.equal(storage.get("asvm_setup_write_token"), token);
location.hash = "#/instances/second";
const restored = await import("./api.ts?reload");
assert.equal(restored.writeToken, token);
assert.equal(location.hash, "#/instances/second");

const calls = [];
let pending;
globalThis.fetch = async (path, options) => {
  const {method, headers, body, signal} = options;
  assert.equal(method, "POST");
  assert.equal(headers["X-Panel-Nonce"], "nonce");
  assert.equal(headers["X-Panel-Write-Token"], token);
  assert.equal(headers["Content-Type"], "application/json");
  if (path === "/api/instances") return Response.json({instances:[]});
  const {env} = JSON.parse(body);
  calls.push([env, path]);
  if (env === "damaged" && path === "/api/panel/status")
    return Response.json({record_error:true, checks:{vm:{status:"pass"}}, panel:{writable:true, auto_egress:true}});
  if (path === "/api/panel/vm/stop") {
    pending = signal;
    return Response.json({operation:{state:"running",action:"vm_stop"}});
  }
  return Response.json({environment:env, checks:{vm:{status:"pass"}}, panel:{writable:true},
    last_egress:{source:env}});
};
const first = createPanel("first"), second = createPanel("second");
await Promise.all([first.refresh(), second.refresh()]);
assert.equal(first.getSnapshot().lastSample.source, "first");
assert.equal(second.getSnapshot().lastSample.source, "second");
await first.getSnapshot().startVmOperation("vm_stop");
assert.equal(calls.length, 2);
first.askStop();
assert.equal(second.getSnapshot().confirmingStop, false);
await first.getSnapshot().startVmOperation("vm_stop");
assert.equal(first.getSnapshot().opRunning, true);
assert.equal(second.getSnapshot().opRunning, false);
first.dispose();
assert.equal(pending.aborted, true);
await first.refresh();
assert.deepEqual(calls, [["first","/api/panel/status"],["second","/api/panel/status"],["first","/api/panel/vm/stop"]]);
second.dispose();

const damaged = createPanel("damaged");
await damaged.refresh();
const limited = damaged.getSnapshot();
assert.equal(limited.pairing.canVerify, false);
await limited.probe();
await limited.runFirefoxAudit("local");
await limited.setAutoEgress(true);
await limited.startVmOperation("vm_start");
damaged.askStop();
await damaged.getSnapshot().startVmOperation("vm_stop");
assert.deepEqual(calls.filter(([name]) => name === "damaged").map(([,path]) => path),
  ["/api/panel/status", "/api/panel/vm/stop"]);
damaged.dispose();

globalThis.fetch = async () => Response.json({error:"部署目录不可信", control_blocked:true},{status:503});
const unsafe = createPanel("unsafe");
await unsafe.refresh();
assert.equal(unsafe.getSnapshot().canControl,false);
assert.match(unsafe.getSnapshot().localError,/部署目录/);
unsafe.dispose();

const summary = {vm:"Running", pairing:"ready", operation:null, external_lock:false};
assert.equal(restored.summaryPairing(summary, false), "ready");
assert.equal(restored.summaryPairing(summary, true), "unverified");
for (const change of [{expired:true}, {vm:"Stopped"}, {vm:"unknown"}, {vm:"Broken"}, {external_lock:true},
  {operation:{state:"running"}}, {pairing:"unverified"}]) {
  assert.equal(restored.summaryPairing({...summary, ...change}, false), "unverified");
}

mock.timers.enable({apis:["setTimeout","setInterval"]});
const settle = () => new Promise(resolve => setImmediate(resolve));
let generation = 1, running = true, locked = false, pairing = "ready", requests = 0;
let finish, readySignal;
const panel = createPanel("legacy");
const snapshot = () => panel.getSnapshot().pairing;
globalThis.fetch = async (path, {signal}) => {
  if (path === "/api/instances")
    return Response.json({instances:[{env:"legacy", deployed:true, state:"idle", pairing}]});
  if (path === "/api/panel/status")
    return Response.json({checks:{vm:{status:running ? "pass" : "stopped"}}, panel:{writable:true, generation}});
  if (path === "/api/panel/summary") return Response.json({...summary, pairing});
  if (path === "/api/panel/operation")
    return Response.json({generation, external_lock:locked});
  if (path === "/api/ready") {
    requests++;
    readySignal = signal;
    return new Promise(resolve => { finish = () => resolve(Response.json({pairing:"ready"})); });
  }
  if (path === "/api/panel/vm/stop")
    return Response.json({generation:++generation, operation:{state:"running",action:"vm_stop"}});
  throw new Error("Unexpected request " + path);
};
await panel.refresh();
await settle();
assert.equal(snapshot().canVerify, true);
assert.equal(snapshot().item.pairing, "ready");
assert.equal(requests, 0);
const delayed = snapshot().verify();
panel.askStop();
await panel.getSnapshot().startVmOperation("vm_stop");
assert.equal(readySignal.aborted, true);
assert.equal(snapshot().canVerify, false);
running = false;
pairing = "unverified";
mock.timers.tick(1500);
await settle();
assert.equal(snapshot().canVerify, false);
await snapshot().verify();
assert.equal(requests, 1);
running = true;
generation++;
mock.timers.tick(5000);
await settle();
assert.equal(snapshot().canVerify, true);
finish();
await delayed;
assert.equal(snapshot().item.pairing, "unverified");
const checked = snapshot().verify();
finish();
await checked;
assert.equal(snapshot().item.pairing, "ready");
await panel.refresh();
await settle();
assert.equal(snapshot().item.pairing, "unverified");
const restart = snapshot().verify();
generation++;
finish();
await restart;
await settle();
assert.equal(snapshot().item.pairing, "unverified");
assert.equal(snapshot().canVerify, true);
const external = snapshot().verify();
locked = true;
finish();
await external;
assert.equal(snapshot().canVerify, false);
assert.equal(snapshot().item.pairing, "unverified");
assert.equal(requests, 4);
panel.dispose();
const checks = Object.fromEntries(["vm","vm_agent","host_proxy","tunnel_agent","tunnel_listener","firewall",
  "nftables.service","systemd-networkd.service","mihomo.service","clash_rules","clash_connections",
  "dns_isolation","ipv6_isolation","guest_tz"].map(key=>[key,{status:"pass"}]));
checks.browser = {value:"active",invocation_id:"same"};
let rtc = "pass", audits = 0, denied = false;
globalThis.fetch = async path => {
  if (path === "/api/instances") return Response.json({instances:[]});
  if (path === "/api/panel/status") return Response.json({checks,panel:{writable:true}});
  if (path === "/api/panel/firefox-audit-stun") {
    audits++;
    if (denied) return Response.json({error:"isolation_unverified"},{status:409});
    return Response.json({mode:"stun",status:"ok",checked_at:"history",webrtc:{state:rtc}});
  }
  if (path === "/api/panel/firefox-audit") return Response.json({mode:"local",status:"ok"});
  throw new Error(path);
};
const audit = createPanel("audit");
const sample = () => audit.getSnapshot().firefoxAudit;
await audit.refresh();
for (const id of ["firewall","clash_rules","dns_isolation","ipv6_isolation","tunnel_listener"]) {
  await audit.getSnapshot().runFirefoxAudit("stun");
  checks.clash_connections = {status:"not_run",value:0};
  await audit.refresh();
  assert.equal(sample().stale,false);
  checks.clash_connections = {status:"pass"};
  checks[id].status = "fail";
  await audit.refresh();
  assert.equal(sample().stale,true,id);
  const count = audits;
  await audit.getSnapshot().runFirefoxAudit("stun");
  assert.equal(audits,count);
  assert.ok(audit.getSnapshot().isolationReason);
  checks[id].status = "pass";
  await audit.refresh();
  assert.equal(sample().stale,true);
  assert.equal(sample().checked_at,"history");
  assert.equal(sample().webrtc.state,rtc);
  rtc = "fail";
}
denied = true;
await audit.getSnapshot().runFirefoxAudit("stun");
await settle();
assert.equal(sample().webrtc.state,"fail");
assert.equal(audit.getSnapshot().probeError,"isolation_unverified");
checks.firewall.status = "unknown";
await audit.refresh();
await audit.getSnapshot().runFirefoxAudit("local");
assert.equal(sample().mode,"local");
checks.firewall.status = "pass";
audit.dispose();

const routeCalls = [];
let activePairing = "ready";
globalThis.fetch = async (path, {signal}) => {
  if (path === "/api/instances")
    return Response.json({instances:[{env:"route", deployed:true, state:"idle", pairing:activePairing}]});
  if (path === "/api/panel/status")
    return Response.json({checks,panel:{writable:true,generation:1,auto_egress:true}});
  if (path === "/api/panel/operation") return Response.json({generation:1});
  if (path === "/api/ready") {
    readySignal = signal;
    return new Promise(resolve => { finish = () => resolve(Response.json({pairing:"ready"})); });
  }
  routeCalls.push(path);
  if (path === "/api/panel/egress") activePairing = "unverified";
  return Response.json({status:path.endsWith("/auto") ? "pass" : "fail",generation:1});
};
for (const id of ["clash_rules","host_proxy","firewall","dns_isolation","tunnel_listener","clash_connections"]) {
  checks[id].status = "fail";
  const blocked = createPanel("route");
  await blocked.refresh();
  await settle();
  assert.equal(blocked.getSnapshot().isolationWarning,true);
  assert.deepEqual(routeCalls,[],id);
  blocked.dispose();
  checks[id].status = "pass";
}
checks.clash_connections = {status:"not_run",value:0};
const route = createPanel("route");
await route.refresh();
await settle();
assert.deepEqual(routeCalls,["/api/panel/egress/auto"]);
assert.equal(route.getSnapshot().pairing.item.pairing,"ready");
const oldCheck = route.getSnapshot().pairing.verify();
await route.getSnapshot().probe();
assert.equal(readySignal.aborted,true);
finish();
await oldCheck;
await settle();
assert.equal(route.getSnapshot().pairing.item.pairing,"unverified");
assert.equal(route.getSnapshot().lastSample.status,"fail");
route.dispose();

globalThis.window = Object.assign(new EventTarget(), {setTimeout, clearTimeout, setInterval, clearInterval});
let completeValidation;
let validations = 0;
const invalid = [];
globalThis.fetch = async path => {
  assert.equal(path, "/api/accept/current");
  validations++;
  return new Promise(resolve => { completeValidation = () => resolve(Response.json({current:false})); });
};
const stop = restored.watchAcceptance({ticket:"test"},Date.now()+180000, message=>invalid.push(message));
mock.timers.tick(15000);
window.dispatchEvent(new Event("focus"));
mock.timers.tick(15000);
assert.equal(validations,1);
mock.timers.tick(150001);
assert.equal(invalid.length,1);
assert.match(invalid[0],/过期/);
completeValidation();
await settle();
assert.equal(invalid.length,1);
stop();
const cancel = restored.watchAcceptance({ticket:"old"},Date.now()+180000, message=>invalid.push(message));
window.dispatchEvent(new Event("focus"));
cancel();
completeValidation();
await settle();
assert.equal(invalid.length,1);
const watched = {kind:"vm",name:"demo",ticket:"watched"};
const observed = [];
globalThis.fetch = async (path, {body}) => {
  if (path.endsWith("/firefox-audit-stun")) return Response.json({webrtc:{state:"fail"}});
  assert.equal(path,"/api/accept/current");
  observed.push(JSON.parse(body));
  return Response.json({current:observed.length === 1});
};
const unwatch = restored.watchAcceptance(watched,Date.now()+180000, message=>invalid.push(message));
await settle();
await restored.api("panel/firefox-audit-stun",{env:"other"});
await settle();
assert.deepEqual(observed,[watched]);
await restored.api("panel/firefox-audit-stun",{env:"demo"});
await settle();
assert.deepEqual(observed,[watched,watched]);
assert.equal(invalid.length,2);
unwatch();
delete globalThis.window;

mock.timers.reset();

mode = "control";
location.hash = "#write=" + token;
const standalone = await import("./api.ts?control");
assert.equal(storage.get("sandbox_panel_write_token"), token);
globalThis.fetch = async (path, {headers,body}) => {
  assert.equal(path, "/api/status");
  assert.equal(headers["X-Panel-Nonce"], "nonce");
  assert.equal(headers["X-Panel-Write-Token"], undefined);
  assert.equal(body,undefined);
  return Response.json({});
};
await standalone.panelRequest("/api/status", "", new AbortController().signal, false);
mode = "readonly";
const readonly = await import("./api.ts?readonly");
assert.equal(readonly.writeToken, "");

const fields = new FormData();
for (const [key,value] of Object.entries({
  protocol:"vmess",server:"192.0.2.1",port: "443",tls:"on", sni:"test.invalid",
  uuid:"synthetic", mounts:" /one\n\n /two ", agentspeed:"on"
})) fields.set(key,value);
const request = await deploymentRequest(fields);
assert.deepEqual(request.landing, {
  type:"vmess", server:"192.0.2.1", port:443, tls:true, servername:"test.invalid",
  uuid:"synthetic", alterId:0, cipher:"auto"
});
assert.deepEqual(request.mounts, ["/one","/two"]);
assert.equal(request.agentspeed, true);
fields.set("landing-file",new File(["{}"],"node.json"));
const imported = await deploymentRequest(fields);
assert.equal(imported.landing, undefined);
assert.equal(imported.landing_import,"{}");
fields.set("landing-file",new File(["x".repeat(48*1024+1)],"large.json"));
await assert.rejects(deploymentRequest(fields),/48 KB/);
console.log("PASS · authorization, instance isolation, stop confirmation, pairing lifecycle and races, automatic probe isolation, report expiry, deployment payloads");
