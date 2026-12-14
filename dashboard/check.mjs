// No DOM renderer, real instance, or network access required.
import assert from "node:assert/strict";
import { mock } from "node:test";
import { readFileSync } from "node:fs";
import { parseLanding, parseLandingInput } from "./landing.ts";
import { canDeploy, canRebind, deploymentRequest, ruleAddress, vmAction, hostAction } from "./request.ts";

// Keep secrets and diagnostics out of the wallpaper captured by Liquid Glass.
const html = readFileSync(new URL("../host/status-panel.html", import.meta.url), "utf8");
assert.ok(html.includes('</div><div id="root" data-glass-skip="">'), "Exclude the app from glass backdrop sampling");
assert.ok(html.includes('<meta property="csp-nonce" nonce="__PANEL_NONCE__">'), "UI SDK styles need the panel nonce");

const measured = {result:{egress_ip:"192.0.2.1", timezone:"Asia/Tokyo"}};
assert.equal(canDeploy(measured), true);
for (const result of [{}, {egress_ip:"192.0.2.1"}, {timezone:"UTC"}]) assert.equal(canDeploy({result}), false);
for (const probe of [{}, {...measured, checking:true}, {...measured, failure:"changed"}])
  assert.equal(canDeploy(probe), false);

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
const { createPanel, exitMatches, showVMCommand, hostCommandChecked, canChangeHostHandler, timezoneState, previousExit, rememberExit } = await import("./panel.js");
rememberExit("host/work", {...measured.result, meta:{city:"Tokyo",loc:"0,0"}, ticket:"private"}, "部署前实测");
assert.equal(previousExit("vm/work"), undefined);
assert.equal(previousExit("host/work").meta.city, "Tokyo");
assert.equal(previousExit("host/work").meta.loc, undefined);
assert.equal(previousExit("host/work").ticket, undefined);
rememberExit("host/work", {egress_ip:"192.0.2.1"}, "上次实测", true);
assert.equal(previousExit("host/work").locationMismatch, true);
assert.equal(previousExit("host/work").timezone, undefined);
rememberExit("host/work", measured.result, "上次实测");
assert.equal(previousExit("host/work").locationMismatch, false);
const launchable = {managed:true, deployed:true, state:"complete", readiness:"unverified"};
assert.equal(canRebind({...launchable,readiness:"failed"}),true);
for (const change of [{state:"running"}, {deployed:false}, {control_blocked:true}, {record_error:true}])
  assert.equal(canRebind({...launchable,...change}),false);
const readyHome = {local:{checks:{vm:{status:"pass"},claude_binary:{status:"pass"}}}, readiness:{item:launchable}};
assert.equal(showVMCommand(readyHome), true);
for (const change of [{managed:false}, {state:"failed"}, {control_blocked:true}, {readiness:"failed"}])
  assert.ok(!showVMCommand({...readyHome, readiness:{item:{...launchable,...change}}}));
for (const change of [{opRunning:true}, {isolationWarning:true}, {localError:"stale"},
  {local:{checks:{vm:{status:"stopped"}}}}, {local:{checks:{vm:{status:"pass"}, firewall:{status:"fail"}}}}])
  assert.ok(!showVMCommand({...readyHome, ...change}));
const contract = {title:"命令环境隔离",state:"pass"};
const staleDefault = {kind:"managed", ready:false, default:true, restore:true, checks:{cli:false}};
assert.ok(canChangeHostHandler(staleDefault));
for (const change of [{default:false}, {default:null}, {restore:false}, {kind:"ny"}, {checks:{}}])
  assert.ok(!canChangeHostHandler({...staleDefault,...change}));
assert.ok(canChangeHostHandler({...staleDefault,ready:true,default:false,checks:{cli:true}}));
assert.ok(hostCommandChecked([contract]));
assert.ok(!hostCommandChecked([{...contract, state:"manual"}]));
assert.ok(!hostCommandChecked([contract, {title:"主机应用与命令",state:"fail"}]));
const sampleZones = {expected:{timezone:"UTC"}, actual:{timezone:"UTC"}};
const guestZone = (system_tz, status="pass") => ({checks:{guest_tz:{system_tz, status}}});
assert.equal(timezoneState(sampleZones, guestZone("UTC")), "matched");
assert.equal(timezoneState(sampleZones, guestZone("UTC", "fail")), "attention");
assert.equal(timezoneState(sampleZones, guestZone("Asia/Tokyo")), "mismatch");
assert.equal(timezoneState(sampleZones), "unknown");
assert.equal(location.hash, "");
assert.equal(storage.get("asvm_setup_write_token"), token);
location.hash = "#/instances/second";
const restored = await import("./api.ts?reload");
assert.equal(restored.writeToken, token);
assert.equal(location.hash, "#/instances/second");
const firstVM = {env:"one"}, secondVM = {env:"two"};
assert.equal(restored.currentVM([], "one"), undefined);
assert.equal(restored.currentVM([firstVM], "old"), firstVM);
assert.equal(restored.currentVM([firstVM, secondVM], ""), undefined);
assert.equal(restored.currentVM([firstVM, secondVM], "old"), undefined);
assert.equal(restored.currentVM([firstVM, secondVM], "two"), secondVM);
globalThis.fetch = async () => Response.json({});
await assert.rejects(restored.instances(), /无法读取本机 VM/);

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
  if (path === "/api/panel/egress/auto/on") return Response.json({auto_egress:true});
  if (path === "/api/panel/egress/auto/off") return Response.json({}, {status:409});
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
await second.getSnapshot().setAutoEgress(true);
assert.equal(second.getSnapshot().local.panel.auto_egress, true);
await second.getSnapshot().setAutoEgress(false);
assert.equal(second.getSnapshot().probeError, "preference_failed");
assert.equal(second.getSnapshot().local.panel.auto_egress, true);
second.dispose();

const damaged = createPanel("damaged");
await damaged.refresh();
const limited = damaged.getSnapshot();
assert.equal(limited.readiness.canVerify, false);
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

const summary = {vm:"Running", readiness:"ready", operation:null, external_lock:false};
assert.equal(restored.summaryReadiness(summary, false), "ready");
assert.equal(restored.summaryReadiness(summary, true), "unverified");
for (const change of [{expired:true}, {vm:"Stopped"}, {vm:"unknown"}, {vm:"Broken"}, {external_lock:true},
  {operation:{state:"running"}}, {readiness:"unverified"}]) {
  assert.equal(restored.summaryReadiness({...summary, ...change}, false), "unverified");
}

mock.timers.enable({apis:["setTimeout","setInterval"]});
const settle = () => new Promise(resolve => setImmediate(resolve));
let generation = 1, running = true, locked = false, readiness = "ready", requests = 0;
let finish, readySignal;
const panel = createPanel("legacy");
const snapshot = () => panel.getSnapshot().readiness;
globalThis.fetch = async (path, {signal}) => {
  if (path === "/api/instances")
    return Response.json({instances:[{env:"legacy", deployed:true, state:"idle", readiness}]});
  if (path === "/api/panel/status")
    return Response.json({checks:{vm:{status:running ? "pass" : "stopped"}}, panel:{writable:true, generation}});
  if (path === "/api/panel/summary") return Response.json({...summary, readiness});
  if (path === "/api/panel/operation")
    return Response.json({generation, external_lock:locked});
  if (path === "/api/ready") {
    requests++;
    readySignal = signal;
    return new Promise(resolve => { finish = () => resolve(Response.json({readiness:"ready"})); });
  }
  if (path === "/api/panel/vm/stop")
    return Response.json({generation:++generation, operation:{state:"running",action:"vm_stop"}});
  throw new Error("Unexpected request " + path);
};
await panel.refresh();
await settle();
assert.equal(snapshot().canVerify, true);
assert.equal(snapshot().item.readiness, "ready");
assert.equal(requests, 0);
const delayed = snapshot().verify();
panel.askStop();
await panel.getSnapshot().startVmOperation("vm_stop");
assert.equal(readySignal.aborted, true);
assert.equal(snapshot().canVerify, false);
running = false;
readiness = "unverified";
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
assert.equal(snapshot().item.readiness, "unverified");
const checked = snapshot().verify();
finish();
await checked;
assert.equal(snapshot().item.readiness, "ready");
await panel.refresh();
await settle();
assert.equal(snapshot().item.readiness, "unverified");
const restart = snapshot().verify();
generation++;
finish();
await restart;
await settle();
assert.equal(snapshot().item.readiness, "unverified");
assert.equal(snapshot().canVerify, true);
const external = snapshot().verify();
locked = true;
finish();
await external;
assert.equal(snapshot().canVerify, false);
assert.equal(snapshot().item.readiness, "unverified");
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
let activeReadiness = "ready";
globalThis.fetch = async (path, {signal}) => {
  if (path === "/api/instances")
    return Response.json({instances:[{env:"route", deployed:true, state:"idle", readiness:activeReadiness}]});
  if (path === "/api/panel/status")
    return Response.json({checks,panel:{writable:true,generation:1,auto_egress:true}});
  if (path === "/api/panel/operation") return Response.json({generation:1});
  if (path === "/api/ready") {
    readySignal = signal;
    return new Promise(resolve => { finish = () => resolve(Response.json({readiness:"ready"})); });
  }
  routeCalls.push(path);
  if (path === "/api/panel/egress") activeReadiness = "unverified";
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
const home = createPanel("route", false);
await home.refresh();
await settle();
assert.deepEqual(routeCalls, []);
home.dispose();
const route = createPanel("route");
await route.refresh();
await settle();
assert.deepEqual(routeCalls,["/api/panel/egress/auto"]);
assert.equal(route.getSnapshot().readiness.item.readiness,"ready");
const oldCheck = route.getSnapshot().readiness.verify();
await route.getSnapshot().probe();
assert.equal(readySignal.aborted,true);
finish();
await oldCheck;
await settle();
assert.equal(route.getSnapshot().readiness.item.readiness,"unverified");
assert.equal(route.getSnapshot().lastSample.status,"fail");
route.getSnapshot().markPreviousSamples();
assert.equal(route.getSnapshot().lastSample.stale,true);
route.dispose();

// Run the actual store, including same-origin BroadcastChannel delivery across tabs.
{
  const env = "combined";
  const valid = {ip:"192.0.2.4",timezone:"Asia/Tokyo"};
  let actual = valid, rtcState = "pass", stamp, epoch = 1, delayed, release;
  let ready = "ready", deployed = "complete";
  const local = {...checks, guest_tz:{status:"pass",system_tz:valid.timezone}};
  for (const key of ["guest_locale","systemd_hardening","claude_env_hygiene","mount_boundary","claude_binary"])
    local[key] = {status:"pass"};
  const matching = {actual:valid,expected:valid,status:"pass",checked_at:new Date().toISOString()};
  assert.ok(exitMatches(matching,{checks:local}));
  for (const checked_at of [undefined, "invalid", new Date(Date.now()-301000).toISOString()])
    assert.ok(!exitMatches({...matching,checked_at},{checks:local}));
  const hit = [], statuses = [];
  let mismatch = false;
  globalThis.fetch = async (path,{body})=>{
    if (path!=="/api/instances") assert.deepEqual(JSON.parse(body),{env});
    const checked_at = new Date().toISOString();
    const verification = {readiness:stamp ? ready : "unverified",checked_at:stamp};
    if (path==="/api/instances") return Response.json({instances:[{env,...launchable,...verification,state:deployed}]});
    if (path==="/api/panel/status") {
      const next=statuses.shift();
      if (next==="offline") throw new Error("offline");
      if (next==="wait") await new Promise(resolve=>{release=resolve;});
      const generation=epoch;
      if (next==="restart") epoch++;
      return Response.json({environment:env,checks:local,stale:next==="stale" || next==="restart",
        panel:{writable:true,generation,current_generation:epoch,auto_egress:true}});
    }
    if (path==="/api/panel/operation") return Response.json({generation:epoch});
    if (path==="/api/panel/summary") return Response.json({...summary,...verification});
    hit.push(path);
    if (path==="/api/ready") {
      stamp = checked_at;
      return Response.json({readiness:ready,checked_at});
    }
    if (path==="/api/panel/egress") {
      if (delayed) await new Promise(resolve=>{ release=resolve; });
      if (mismatch) {
        stamp=undefined; // observe_panel clears the server readiness stamp on an exit failure.
        return Response.json({status:"fail",actual:{...valid,ip:"192.0.2.8"},expected:valid,checked_at,generation:epoch});
      }
      return Response.json({status:actual ? "pass" : "fail",actual,expected:valid,checked_at,generation:epoch});
    }
    if (path==="/api/panel/firefox-audit-stun") return Response.json({mode:"stun",status:"ok",
      webrtc:{state:rtcState},invocation_id:"same",generation:epoch,checked_at});
    throw new Error(path);
  };
  const tab = createPanel(env,false), other = createPanel(env,false);
  const view = tab.getSnapshot;
  async function run(target=tab) {
    hit.length=0;
    await target.getSnapshot().inspect();
    await settle();
    return target.getSnapshot().inspection;
  }
  await tab.refresh(); await other.refresh(); await settle();
  assert.deepEqual(hit,[]);
  assert.equal(showVMCommand(view()),true);
  local.claude_binary.status="unknown";
  await tab.refresh(); await settle();
  assert.equal(showVMCommand(view()),false);
  assert.equal((await run()).tone,"unknown");
  assert.deepEqual(hit,[]);
  delete local.claude_binary;
  await tab.refresh(); await settle();
  assert.equal(showVMCommand(view()),false,"older collectors cannot prove the CLI version");
  local.claude_binary={status:"pass"};
  const good = await run();
  assert.equal(good.tone,"pass",good.note);
  assert.deepEqual(hit,["/api/ready","/api/panel/egress","/api/panel/firefox-audit-stun"]);
  await view().probe();
  assert.equal(view().inspection,good);
  assert.ok(!good.stale);
  assert.notEqual(good.exit,view().lastSample,"independent resampling keeps the report's original sample");
  rtcState="fail";
  const failure=await run(other);
  await settle();
  assert.equal(failure.tone,"fail",failure.note);
  assert.match(failure.note,/IP 候选/);
  assert.ok(!failure.stale && !failure.exit.stale,"a tab does not invalidate its own evidence");
  assert.ok(good.stale && !view().lastSample.stale,"Firefox failures invalidate the other tab's report only");
  other.dispose();
  mismatch=true;
  const wrongExit=await run();
  mock.timers.tick(5000);
  await settle();
  assert.equal(view().readiness.item.readiness,"unverified");
  assert.equal(wrongExit.tone,"fail");
  assert.ok(!wrongExit.stale,"the server revokes readiness, not the new exit failure");
  assert.equal(wrongExit.ready,undefined);
  assert.deepEqual(hit,["/api/ready","/api/panel/egress"]);
  mock.timers.tick(180002);
  await settle();
  assert.ok(wrongExit.stale);
  const changedRoute=await run();
  mismatch=false;
  await view().probe();
  assert.ok(!changedRoute.stale,"a separate good sample cannot replace the full check");
  local.clash_rules.fingerprint="new";
  await tab.refresh(); await settle();
  assert.ok(changedRoute.stale);
  rtcState="pass";
  statuses.push("stale","stale","wait");
  const retry=run(); await settle();
  assert.equal(statuses.length,0,"the current check must consume both allowed status retries");
  assert.ok(view().inspection.running);
  release();
  assert.equal((await retry).tone,"pass");
  assert.deepEqual(hit,["/api/ready","/api/panel/egress","/api/panel/firefox-audit-stun"]);
  statuses.push("stale","wait");
  const interrupted=run(); await settle();
  view().cancelInspection();
  release();
  assert.ok((await interrupted).cancelled);
  assert.deepEqual(hit,[]);
  statuses.push("restart");
  assert.ok((await run()).stale);
  assert.deepEqual(hit,[]);
  assert.ok(view().readiness.canVerify);
  for (const cases of [["stale","offline"],["stale","stale","stale"]]) {
    statuses.push(...cases);
    assert.equal((await run()).tone,"unknown");
    assert.ok(view().localError && !view().readiness.canVerify);
    assert.deepEqual(hit,[]);
    await tab.refresh(); await settle();
    assert.ok(view().readiness.canVerify);
  }
  for (rtcState of ["observed","unknown","untested",undefined]) {
    assert.equal((await run()).tone,rtcState==="observed" ? "observed" : "unknown");
  }
  for (actual of [null,{}, {...valid,timezone:"UTC"}, {...valid,ip:"192.0.2.8"}]) {
    assert.notEqual((await run()).tone,"pass");
    assert.deepEqual(hit,["/api/ready","/api/panel/egress"]);
  }
  actual=valid;
  ready="failed";
  const blocked=await run();
  assert.equal(blocked.tone,"fail");
  assert.ok(!blocked.stale);
  assert.deepEqual(hit,["/api/ready"]);
  ready="ready";
  delayed=true;
  const cancel=run(); await settle();
  await view().inspect(); await view().probe();
  view().cancelInspection();
  release();
  assert.ok((await cancel).cancelled);
  assert.deepEqual(hit,["/api/ready","/api/panel/egress"]);
  const changed=run(); await settle();
  epoch++;
  release();
  assert.ok((await changed).stale);
  assert.deepEqual(hit,["/api/ready","/api/panel/egress"]);
  delayed=false;
  await tab.refresh(); await settle();
  rtcState="pass";
  const fresh=await run();
  assert.equal(fresh.tone,"pass");
  mock.timers.tick(180002);
  await settle();
  assert.ok(fresh.stale);
  deployed="failed";
  await tab.refresh(); await settle();
  await run();
  assert.deepEqual(hit,[]);
  assert.equal(showVMCommand(view()),false);
  deployed="complete";
  await tab.refresh(); await settle();
  delayed=true;
  const abandoned=run(); await settle();
  const before=view();
  tab.dispose();
  release(); await abandoned;
  assert.equal(view(),before);
  assert.deepEqual(hit,["/api/ready","/api/panel/egress"]);
  console.log("PASS · full VM check order, evidence, stop, disposal, expiry, legacy command and cross-tab failure");
}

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

const vmPlan = {
  ticket:"test", summary:"demo", host_port:8080, mounts:[],
  ports:{SSH_LOCAL_PORT:1001, BROWSER_VNC_PORT:1003},
  requires_maintenance:false, host_maintenance:false, vm_maintenance:false
};
assert.equal(vmAction(vmPlan), "deploy");
for (const side of ["host_maintenance","vm_maintenance"]) {
  assert.equal(vmAction({...vmPlan,[side]:true,requires_maintenance:true}), "maintenance");
  assert.throws(()=>vmAction({...vmPlan,[side]:true}));
  assert.throws(()=>vmAction({...vmPlan,[side]:undefined}));
}
for (const missing of ["ticket","summary","ports","mounts","requires_maintenance"])
  assert.throws(()=>vmAction({...vmPlan,[missing]:undefined}));
const hostPlan = {ticket:"test", maintenance:false, action:"publish"};
assert.equal(hostAction(hostPlan),"deploy");
assert.equal(hostAction({...hostPlan,action:"listener",maintenance:true}),"maintenance");
assert.equal(hostAction({...hostPlan,action:"install",package:"demo"}),"install");
assert.equal(hostAction({action:"reload",maintenance:false}),"reload");
for (const drift of [{action:"listener"},{action:"install"},{action:"unknown"},{ticket:""},
  {maintenance:true},{maintenance:undefined},{package:"unexpected"}])
  assert.throws(()=>hostAction({...hostPlan,...drift}));
console.log("PASS · VM and host preflight, maintenance, installation, reload and incomplete plans");

const fields = new FormData();
for (const [key,value] of Object.entries({
  subscription:"current", node:"Test", "source-file":"/unused/legacy.yaml",
  protocol:"vmess",server:"192.0.2.1",port: "443",tls:"on", sni:"test.invalid",
  uuid:"synthetic", mounts:" /one\n\n /two ", agentspeed:"on"
})) fields.set(key,value);
const request = await deploymentRequest(fields);
assert.equal(request.subscription,"current");
for (const client of ["party","flclash"]) {
  fields.set("client",client);
  fields.set("controller-choice","fixture");
  const local = await deploymentRequest(fields);
  assert.deepEqual(local, {env:"", client, node:"Test", mounts:[], landing:request.landing});
  fields.set("env","original-vm");
  fields.set("rebind","true");
  assert.deepEqual(await deploymentRequest(fields),{...local,env:"original-vm",rebind:true});
  fields.delete("rebind");
  fields.delete("env");
  assert.equal(ruleAddress(local),"192.0.2.1");
}
fields.delete("client");
assert.equal(ruleAddress({landing_import:'proxies:\n- server: "192.0.2.1"\n  port: 443'}),"192.0.2.1");
assert.equal(ruleAddress({landing_import:'{"server":"192.0.2.1","port":443}'}),"192.0.2.1");
assert.equal(ruleAddress({landing_import:'server: 192.0.2.1\nserver: 192.0.2.3'}),"");
assert.equal(request.node,"Test");
assert.ok(!("subscription_file" in request));
assert.deepEqual(request.landing, {
  type:"vmess", server:"192.0.2.1", port:443, tls:true, servername:"test.invalid",
  uuid:"synthetic", alterId:0, cipher:"auto"
});
assert.deepEqual(request.mounts, []);
for (const key of ["egress_ip","timezone","assets","agentspeed"]) assert.equal(key in request,false);
const server = "192.0.2.1", port = 443;
const endpoint = server+":"+port;
const auth = {type:"socks5",server,port,username:"demo",password:"test"};
for (const input of [endpoint+":demo:test", "demo:test@"+endpoint, "socks5://demo:test@"+endpoint,
  "socks://"+btoa("demo:test")+"@"+endpoint]) assert.deepEqual(parseLanding(input),auth);
assert.deepEqual(parseLanding("https://demo:t%40st@"+endpoint),{...auth,type:"http",password:"t@st",tls:true});
const shared = "socks://"+encodeURIComponent(btoa("demo:abc"))+"@gateway.example:443#test%2B%E7%BE%8E";
assert.match(shared,/%3D@/);
assert.deepEqual(parseLanding(shared),{...auth,server:"gateway.example",password:"abc"});
assert.equal(parseLanding("mixed://"+endpoint).type,"socks5");
assert.deepEqual(parseLanding("socks://"+btoa("demo:test@"+endpoint)),auth);
assert.deepEqual(parseLanding("hy2://test@gateway.example:443/?sni=example.org&obfs=salamander&obfs-password=demo"),
  {type:"hysteria2",server:"gateway.example",port,password:"test",sni:"example.org",obfs:"salamander","obfs-password":"demo"});
const wgKey = btoa("a".repeat(32));
const wgText = ["[Interface]","PrivateKey = "+wgKey,"Address = 10.0.0.2/32","[Peer]","PublicKey = "+wgKey,
  "AllowedIPs = 0.0.0.0/0, ::/0","Endpoint = gateway.example:443"].join("\n");
const wg = {type:"wireguard",server:"gateway.example",port,ip:"10.0.0.2","private-key":wgKey,"public-key":wgKey};
assert.deepEqual(parseLanding(wgText),wg);
assert.deepEqual(parseLanding("wg://"+wgKey+"@gateway.example:443?address=10.0.0.2/32&publickey="+wgKey),wg);
fields.set("landing-link",wgText.replaceAll("\n","\\n"));
assert.deepEqual(parseLandingInput(fields.get("landing-link")), wg);
assert.deepEqual((await deploymentRequest(fields)).landing,wg);
for (const bad of [wgText+"\nPostUp=secret",wgText+"\n[Peer]",wgText.replace("0.0.0.0/0","10.0.0.0/8"),
  "hy2://test@gateway.example:443?insecure=1","socks://bad..example:443"]) assert.throws(()=>parseLanding(bad));
const ss = {type:"ss",server,port,cipher:"aes-128-gcm",password:"test"};
assert.deepEqual(parseLanding("ss://"+btoa("aes-128-gcm:test")+"@"+endpoint+"#test"),ss);
assert.deepEqual(parseLanding("ss://"+btoa("aes-128-gcm:test@"+endpoint)),ss);
assert.equal(parseLanding("ss://"+btoa("aes-128-gcm:10%41@"+endpoint)).password,"10%41");
assert.deepEqual(parseLanding("trojan://test@"+endpoint+"?sni=test.invalid"),{
  type:"trojan",server,port,password:"test",tls:true,sni:"test.invalid"});
assert.deepEqual(parseLanding("vmess://"+btoa(JSON.stringify({id:"demo",add:server,port:"443",net:"ws",tls:"tls",path:"/demo"}))),{
  type:"vmess",server,port,uuid:"demo",cipher:"auto",alterId:0,tls:true,network:"ws","ws-opts":{path:"/demo"}});
assert.deepEqual(parseLanding("vless://demo@"+endpoint+"?type=tcp&security=reality&pbk=test&sid=12&fp=chrome&flow=xtls-rprx-vision"),{
  type:"vless",server,port,uuid:"demo",tls:true,flow:"xtls-rprx-vision","client-fingerprint":"chrome",
  "reality-opts":{"public-key":"test","short-id":"12"}});
for (const invalid of ["https://example.invalid/subscription", "198.51.100.258:443", "192.0.2.1:65536",
  "ss://bad", "vmess://bad", "socks5://"+endpoint+"\n"+endpoint, "vless://test@"+endpoint+"?security=tls&security=none",
  "vless://test@"+endpoint+"?unknown=secret", "trojan://secret@"+endpoint+"?security=none"])
  assert.throws(()=>parseLanding(invalid),err=>!err.message.includes("secret"));
fields.set("landing-link",endpoint+":demo:test");
assert.deepEqual((await deploymentRequest(fields)).landing,auth);
const pair = new FormData();
pair.set("first-link","socks5://first.example:1080");
pair.set("landing-link",endpoint+":demo:test");
const two = await deploymentRequest(pair);
assert.deepEqual(two.first_hop,{type:"socks5",server:"first.example",port:1080});
assert.deepEqual(two.landing,auth);
for (const key of ["node","subscription","subscription_file"]) assert.ok(!(key in two));
pair.delete("first-link");
pair.set("first-file",new File(["{}"],"first.json"));
assert.equal((await deploymentRequest(pair)).first_hop_import,"{}");
pair.delete("first-file");
pair.delete("landing-link");
for (const prefix of ["first-",""]) {
  pair.set(prefix+"protocol","socks5");
  pair.set(prefix+"server",prefix+"relay.example");
  pair.set(prefix+"port","1080");
  pair.set(prefix+"password",prefix+"demo");
}
pair.set("first-tls","on");
const manual = await deploymentRequest(pair);
assert.deepEqual(manual.first_hop,{type:"socks5",server:"first-relay.example",port:1080,password:"first-demo",tls:true});
assert.deepEqual(manual.landing,{type:"socks5",server:"relay.example",port:1080,password:"demo",tls:false});
console.log("PASS · separate first and landing VPS credentials, links, file import and manual fields");
fields.set("landing-link","bad");
await assert.rejects(deploymentRequest(fields),/未能识别/);
fields.delete("landing-link");
console.log("PASS · VPS paste, protocol options, malformed data and secret-free errors");
fields.set("landing-file",new File(["{}"],"node.json"));
const imported = await deploymentRequest(fields);
assert.equal(imported.landing, undefined);
assert.equal(imported.landing_import,"{}");
fields.set("landing-file",new File([],"empty.json"));
await assert.rejects(deploymentRequest(fields),/文件为空/);
fields.set("landing-file",new File(["x".repeat(48*1024)],"limit.json"));
assert.equal((await deploymentRequest(fields)).landing_import.length,48*1024);
fields.set("landing-file",new File(["x".repeat(48*1024+1)],"large.json"));
await assert.rejects(deploymentRequest(fields),/48 KB/);
console.log("PASS · authorization, instance isolation, stop confirmation, readiness lifecycle and races, automatic probe isolation, report expiry, deployment payloads");

// The simulation must never inherit this test's authorized console or fetch mock.
import {execFileSync} from "node:child_process";
import {fileURLToPath} from "node:url";
execFileSync(process.execPath,[fileURLToPath(new URL("./check-simulation.mjs",import.meta.url))],{stdio:"inherit"});
