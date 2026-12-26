// No DOM renderer, real instance, or network access required.
import assert from "node:assert/strict";
import { mock } from "node:test";
import { readFileSync } from "node:fs";
import { parseLanding, parseLandingInput } from "./landing.ts";
import { routePrompt, routeExit, hostNameError, suggestVM, vmNameError, canDeploy, canRebind, vmStatusRequest, vmRetry, deploymentRequest, ruleAddress, vmAction, hostAction, preferExisting, shouldMeasure } from "./request.ts";

// Keep secrets and diagnostics out of the wallpaper captured by Liquid Glass.
const html = readFileSync(new URL("../host/status-panel.html", import.meta.url), "utf8");
assert.ok(html.includes('</div><div id="root" data-glass-skip="">'), "Exclude the app from glass backdrop sampling");
assert.ok(html.includes('<meta property="csp-nonce" nonce="__PANEL_NONCE__">'), "UI SDK styles need the panel nonce");

assert.match(hostNameError("studio",["studio"]),/同名主机/);
assert.equal(hostNameError("studio",["other"]),"");
for (const name of ["env","ny","kit","legacy","custom","installers","example","work--2","A"]) assert.ok(hostNameError(name));
assert.equal(hostNameError("work-2"),"");
assert.equal(suggestVM([]),"sandbox");
assert.equal(suggestVM(["sandbox","sandbox-2","sandbox-4"]),"sandbox-3");
for (const name of ["","example","sandbox","test-","1abc","a--b","A","z".repeat(33)]) assert.ok(vmNameError(name,["sandbox"]));
assert.equal(vmNameError("sandbox-2",["sandbox"]),"");
assert.equal(routePrompt("",""),"等待选择首跳");
assert.equal(routePrompt("node",""),"等待填写出口 VPS");
assert.equal(routePrompt("node","server","端口无效"),"请检查出口配置");
assert.equal(routePrompt("node","server"),"尚未实测");
const reloadPlan = {action:"reload",egress_ip:"192.0.2.7",timezone:"UTC"};
assert.equal(routeExit(reloadPlan,undefined),undefined,"retry in progress or failed must hide old exit");
for (const exit of [{egress_ip:"192.0.2.7",timezone:"Asia/Tokyo"},{egress_ip:"192.0.2.8",timezone:"UTC"}])
  assert.equal(routeExit(reloadPlan,exit),exit);
const confirmedPlan={...reloadPlan,action:"publish"};
assert.equal(routeExit(confirmedPlan,undefined),confirmedPlan);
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
const { buildCheckDetails, counts, reportedChecks, gatedRuntimeIds, allCheckIds, createPanel, exitMatches, showVMCommand, hostCheckState, hostGroupIssue, restrictedCoreItem, hostCommandChecked, hostLaunchIssue, hostExitStatus, canChangeHostHandler, hostNeedsDeployment, timezoneState, previousExit, rememberExit } = await import("./panel.js");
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
for (const state of ["failed","action_required"]) {
  assert.equal(canRebind({...launchable,state}),false);
  const retry = {...launchable,state,rebind_error:"原 VM 已保留"};
  assert.equal(canRebind(retry),true);
  for (const change of [{state:"idle"},{state:"running"},{deployed:false},{record_error:true},{control_blocked:true}])
    assert.equal(canRebind({...retry,...change}),false);
}
for (const change of [{state:"running"}, {deployed:false}, {control_blocked:true}, {record_error:true}])
  assert.equal(canRebind({...launchable,...change}),false);
const readyHome = {local:{checks:{vm:{status:"pass"},claude_binary:{status:"pass"}}}, readiness:{item:launchable,canVerify:true}};
assert.equal(showVMCommand(readyHome), true);
for (const change of [{managed:false}, {state:"failed"}, {control_blocked:true}, {readiness:"failed"}])
  assert.ok(!showVMCommand({...readyHome, readiness:{item:{...launchable,...change},canVerify:true}}));
for (const change of [{opRunning:true}, {isolationWarning:true}, {localError:"stale"},
  {local:{checks:{vm:{status:"stopped"}}}}, {local:{checks:{vm:{status:"pass"}, firewall:{status:"fail"}}}}])
  assert.ok(!showVMCommand({...readyHome, ...change}));
const contract = {title:"命令环境隔离",state:"pass"};
const staleDefault = {kind:"managed", ready:false, default:true, restore:true, checks:{cli:false}};
assert.ok(canChangeHostHandler(staleDefault));
assert.ok(canChangeHostHandler({...staleDefault,checks:{}}));
for (const change of [{default:false}, {default:null}, {restore:false}, {kind:"ny"}])
  assert.ok(!canChangeHostHandler({...staleDefault,...change}));
assert.ok(canChangeHostHandler({...staleDefault,ready:true,default:false,checks:{cli:true}}));
const localChecks = [contract, {title:"主机网络启动检查", state:"pass"}, {title:"Chrome WebRTC 策略", state:"pass"}];
const coreLimited = {network:true, core_file:null};
assert.equal(hostCheckState(coreLimited, "core_file"), "restricted");
assert.equal(hostCheckState({network:true}, "core_file"), "untested");
assert.equal(hostCheckState({...coreLimited,network:false}, "core_file"), "unknown");
assert.equal(hostCheckState({...coreLimited,core_file:false}, "core_file"), "fail");
const core = {title:"内核文件",state:"review"};
const dns = {title:"最终 DNS 解析路径",state:"review"};
assert.equal(restrictedCoreItem([...localChecks,core,dns]), core);
assert.equal(restrictedCoreItem([...localChecks,dns]), undefined);
assert.equal(restrictedCoreItem([core,{title:"主机网络启动检查",state:"fail"}]), undefined);
const info = {...core,state:"restricted"};
assert.equal(hostGroupIssue([info]), undefined);
assert.equal(hostGroupIssue([info,{state:"unknown"}]).state, "unknown");
assert.equal(hostGroupIssue([info,{state:"unknown"},{state:"fail"}]).state, "fail");
assert.ok(hostCommandChecked([...localChecks, {title:"最终 DNS 解析路径",state:"manual"},
  {title:"Claude Code 进程联网",state:"untested"}, {title:"Chrome IPv6 实测",state:"untested"}]));
assert.ok(hostCommandChecked([...localChecks, {title:"内核文件",state:"review"}, {title:"代理 DNS 禁用 IPv6",state:"unknown"}]));
for (const check of localChecks) {
  const rest = localChecks.filter(item=>item!==check);
  assert.ok(!hostCommandChecked(rest));
  assert.ok(!hostCommandChecked([...rest, {...check, state:"unknown"}]));
}
assert.ok(!hostCommandChecked([...localChecks, {title:"主机应用与命令",state:"fail"}]));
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
assert.equal(second.getSnapshot().preferenceReset, 1);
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

for (const [flag, agent, expected] of [
  [true, null, "cleanup"], [false, "vm_agent", "cleanup"], [null, "tunnel_agent", "cleanup"],
  [false, null, "start"], [null, null, "start"], [undefined, null, "start"],
]) {
  const paths = [];
  globalThis.fetch = async path => {
    if (path === "/api/instances") return Response.json({instances:[]});
    paths.push(path);
    if (path === "/api/panel/vm/start") return Response.json({operation:{state:"running",action:"vm_start"}});
    if (path === "/api/panel/vm/stop") return Response.json({operation:{state:"running",action:"vm_stop"}});
    const checks = {vm:{status:"stopped"}, vm_agent:{status:"info",value:"unloaded"}, tunnel_agent:{status:"unknown"}};
    if (agent) checks[agent] = {status:"pass",value:"running"};
    return Response.json({checks, panel:{writable:true, tunnel_enabled:flag}, record_error:agent==="vm_agent"});
  };
  const tab = createPanel("residual");
  await tab.refresh();
  const view = tab.getSnapshot();
  assert.equal(view.powerAction, expected);
  if (expected === "cleanup") {
    await view.startVmOperation("vm_start");
    await view.startVmOperation("vm_stop");
    assert.deepEqual(paths, ["/api/panel/status"]);
    tab.askStop();
    assert.equal(tab.getSnapshot().confirmingStop, true);
    await tab.getSnapshot().startVmOperation("vm_stop");
    assert.deepEqual(paths, ["/api/panel/status", "/api/panel/vm/stop"]);
  } else {
    await view.startVmOperation("vm_start");
    assert.deepEqual(paths, ["/api/panel/status", "/api/panel/vm/start"]);
  }
  tab.dispose();
}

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
let broken = false;
let generation = 1, running = true, locked = false, readiness = "ready", requests = 0;
let finish, readySignal;
const panel = createPanel("legacy");
const snapshot = () => panel.getSnapshot().readiness;
globalThis.fetch = async (path, {signal}) => {
  if (path === "/api/instances")
    return Response.json({instances:[{env:"legacy", deployed:true, state:"idle", readiness}]});
  if (path === "/api/panel/status")
    return Response.json({checks:{vm:broken ? {status:"fail",value:"Broken"} : {status:running ? "pass" : "stopped"}}, panel:{writable:true, generation}});
  if (path === "/api/panel/summary") return Response.json({...summary, vm:broken ? "Broken" : running ? "Running" : "Stopped", readiness});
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
broken=true;
mock.timers.tick(5000);
await settle();
assert.equal(panel.getSnapshot().local.checks.vm.value,"Broken");
assert.equal(snapshot().canVerify,false);
broken=false;
running=false;
mock.timers.tick(5000);
await settle();
assert.equal(panel.getSnapshot().local.checks.vm.status,"stopped");
running=true;
mock.timers.tick(5000);
await settle();
assert.equal(snapshot().canVerify,true);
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
  const stoppedBinary=buildCheckDetails("claude_binary",{checks:{vm:{status:"stopped"},claude_binary:{status:"not_run"}}});
  assert.equal(stoppedBinary.glance,"");
  assert.equal(stoppedBinary.rows[0][1],"VM 已停止");
  for (const status of ["pass","fail","unknown",undefined]) {
    const checks = status ? {claude_binary:{status}} : {};
    for (const ids of [gatedRuntimeIds,allCheckIds])
      assert.equal(reportedChecks(ids,checks).includes("claude_binary"), !!status);
  }
  let mismatch = false, conflict, outage;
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
    if (path===outage) return Response.json({error:path.endsWith("egress") ? "collector_unavailable" : "timeout"},
      {status:path.endsWith("egress") ? 503 : 504});
    if (path===conflict) return Response.json({error:"host_deployment_in_progress"},{status:409});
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
      return Response.json({status:actual ? "pass" : "fail",reason:actual ? "matched" : "ip_mismatch",actual,expected:valid,checked_at,generation:epoch});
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
  const goodFetch=globalThis.fetch;
  globalThis.fetch=async(path,options)=>path==="/api/instances" ?
    Response.json({error:"读取失败"},{status:503}) : goodFetch(path,options);
  await tab.refresh(); await settle();
  assert.equal(showVMCommand(view()),false);
  mock.timers.tick(5000);
  await settle();
  assert.equal(showVMCommand(view()),false,"a passive poll cannot restore an older deployment");
  globalThis.fetch=goodFetch;
  local.claude_binary.status="unknown";
  await tab.refresh(); await settle();
  assert.equal(showVMCommand(view()),false);
  assert.equal((await run()).tone,"unknown");
  assert.deepEqual(hit,[]);
  delete local.claude_binary;
  await tab.refresh(); await settle();
  assert.equal(showVMCommand(view()),false,"older collectors cannot prove the CLI version");
  local.claude_binary={status:"pass"};
  assert.equal((await run()).tone,"pass");
  local.guest_tz.system_tz="";
  const incompleteZone=await run();
  assert.equal(incompleteZone.tone,"unknown");
  assert.match(incompleteZone.note,/出口未确认匹配/);
  assert.equal(hit.at(-1),"/api/panel/egress");
  local.guest_tz.system_tz=valid.timezone;
  const previous=view().lastSample;
  globalThis.fetch=async()=>Response.json({error:"正在执行维护，请稍后操作。"},{status:409});
  await view().probe();
  assert.equal(view().lastSample,previous);
  assert.match(view().probeError,/维护/);
  globalThis.fetch=async()=>{throw new TypeError("disconnected");};
  await view().probe();
  assert.match(view().probeError,/asvm/);
  assert.equal(view().lastSample,previous);
  globalThis.fetch=goodFetch;
  outage="/api/panel/egress";
  const noExit=await run();
  assert.equal(noExit.exit.reason,"collector_unavailable");
  assert.deepEqual(noExit.exit.expected,valid);
  assert.equal(noExit.exit.actual,undefined);
  assert.match(noExit.note,/无法获取状态/);
  assert.equal(hit.at(-1),outage);
  outage="/api/panel/firefox-audit-stun";
  const noAudit=await run();
  assert.equal(noAudit.audit.reason,"timeout");
  assert.match(noAudit.note,/超时/);
  outage=undefined;
  for (conflict of ["/api/ready","/api/panel/egress","/api/panel/firefox-audit-stun"]) {
    const {lastSample, firefoxAudit}=view();
    const blocked=await run();
    assert.equal(blocked.tone,"unknown");
    assert.match(blocked.note,/部署主机/);
    assert.equal(hit.at(-1),conflict);
    if (conflict!=="/api/panel/firefox-audit-stun") assert.equal(view().lastSample,lastSample);
    assert.equal(view().firefoxAudit,firefoxAudit);
  }
  conflict="/api/panel/egress/auto/off";
  await view().setAutoEgress(false);
  assert.match(view().probeError,/部署主机/);
  assert.equal(view().preferenceReset,1);
  assert.equal(view().local.panel.auto_egress,true);
  conflict="/api/panel/vm/stop";
  tab.askStop();
  await view().startVmOperation("vm_stop");
  await settle();
  assert.match(view().probeError,/部署主机/);
  assert.ok(!view().opError && !view().opRunning);
  conflict=undefined;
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
globalThis.document = Object.assign(new EventTarget(), {hidden:false,querySelector:document.querySelector});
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
for (const source of ["focus","visibilitychange"]) {
  let finish, calls=0, expired=false;
  globalThis.fetch=async()=>++calls===1 ? new Promise(resolve=>{finish=resolve;}) : Response.json({current:false});
  const end=restored.watchAcceptance({},Date.now()+180000,()=>{expired=true;});
  const target=source==="focus" ? window : document;
  target.dispatchEvent(new Event(source));
  target.dispatchEvent(new Event(source));
  assert.equal(calls,1);
  finish(Response.json({current:true}));
  await settle();
  assert.equal(calls,2);
  assert.equal(expired,true);
  end();
}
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
// A hidden host detail never polls. A wake-up overtaking a request discards its response.
globalThis.document = Object.assign(new EventTarget(), {hidden:true,querySelector:document.querySelector});
let replies=[], samples=[], dropped=0;
globalThis.fetch=async(path,{body})=>{
  assert.equal(path,"/api/local/checks");
  assert.deepEqual(JSON.parse(body),{name:"work"});
  return new Promise(resolve=>replies.push((problem="",revision=0,changed=false,network=true)=>
    resolve(Response.json({problem,revision,changed,items:[],checks:{network}}))));
};
const {stop:stopHost,verificationSample}=restored.watchHost("work",(data,confirmed)=>samples.push([data?.revision,confirmed]),()=>dropped++);
const wake=hidden=>{document.hidden=hidden;document.dispatchEvent(new Event("visibilitychange"));};
mock.timers.tick(20000);
assert.equal(replies.length,0);
wake(false);
window.dispatchEvent(new Event("focus"));
assert.equal(replies.length,1);
replies.shift()();
await settle();
assert.equal(replies.length,1);
const peer=restored.evidenceChannel({name:"work"});
const unrelated=restored.evidenceChannel({name:"elsewhere"});
unrelated.postMessage(null);
await settle();
assert.equal(samples.at(-1)[0],undefined,"a pre-focus response must not display a launch command");
replies.shift()();
await settle();
assert.deepEqual(samples.at(-1),[0,true]);
window.dispatchEvent(new Event("focus"));
peer.postMessage(null);
await settle();
assert.equal(samples.at(-1)[0],undefined);
replies.shift()();
await settle();
assert.equal(samples.at(-1)[0],undefined);
assert.equal(replies.length,1);
const previousDrops=dropped;
replies.shift()("unknown",1);
await settle();
assert.ok(dropped>previousDrops);
assert.deepEqual(samples.at(-1),[1,false]);
const firstProblemDrops=dropped;
mock.timers.tick(2499);
assert.equal(replies.length,0);
mock.timers.tick(1);
const realNow=Date.now;
const later=Date.now()+3000;
Date.now=()=>later;
replies.shift()("unknown",1);
await settle();
Date.now=realNow;
assert.deepEqual(samples.at(-1),[1,true]);
assert.equal(dropped,firstProblemDrops,"a stable proxy error must not revoke offline restore a second time");
mock.timers.tick(15000);
replies.shift()("",2);
await settle();
assert.deepEqual(samples.at(-1),[2,true]);
// A focus event must withdraw the old green state before a new sample arrives.
window.dispatchEvent(new Event("focus"));
assert.deepEqual(samples.at(-1),[undefined,false]);
assert.equal(replies.length,1);
replies.shift()("",2);
await settle();
assert.deepEqual(samples.at(-1),[2,true]);
// A click may wait through wake + focus, but cannot reuse the sample from either earlier check.
wake(true);
assert.equal(verificationSample(),undefined);
wake(false);
window.dispatchEvent(new Event("focus"));
let granted=0;
const clicked=verificationSample().then(sample=>{ if (sample) granted++; return sample; });
assert.equal(verificationSample(),undefined,"only one pending click");
replies.shift()("",2);
await settle();
assert.equal(granted,0);
replies.shift()("",2);
assert.equal((await clicked).revision,2);
assert.equal(granted,1);
for (const next of [["",2,true],["",3],["",2,false,false],["failed",2]]) {
  window.dispatchEvent(new Event("focus"));
  const waiting=verificationSample();
  assert.ok(waiting instanceof Promise);
  replies.shift()(...next);
  assert.equal(await waiting,undefined);
  window.dispatchEvent(new Event("focus"));
  replies.shift()("",2);
  await settle();
}
window.dispatchEvent(new Event("focus"));
const interruptedClick=verificationSample();
wake(true);
assert.equal(await interruptedClick,undefined);
replies.shift()("",2);
await settle();
wake(false);
replies.shift()("",2);
await settle();
window.dispatchEvent(new Event("focus"));
const staleClick=verificationSample();
peer.postMessage(null);
await settle();
assert.equal(await staleClick,undefined);
replies.shift()("",2);
await settle();
replies.shift()("",2);
await settle();
wake(true);
mock.timers.tick(30000);
assert.equal(replies.length,0);
wake(false);
const unmounted=verificationSample();
stopHost();
assert.equal(await unmounted,undefined);
replies.shift()("",3);
await settle();
assert.equal(samples.at(-1)[0],undefined);
// A damaged entry can still restore its link. Invalidate its tickets without polling.
const offlineEvents=[];
const offlineWatch=restored.watchHost("work",()=>{},()=>offlineEvents.push("invalidate"),false);
window.dispatchEvent(new Event("focus"));
peer.postMessage(null);
await settle();
assert.deepEqual(offlineEvents,["invalidate","invalidate"]);
assert.equal(replies.length,0);
offlineWatch.stop();
const Channels=globalThis.BroadcastChannel;
globalThis.BroadcastChannel=undefined;
const isolated=[];
const isolatedWatch=restored.watchHost("work",s=>isolated.push(s?.revision),()=>{});
replies.shift()("",4);
await settle();
isolatedWatch.afterFailure();
assert.deepEqual(isolated,[4,undefined]);
assert.equal(replies.length,1);
replies.shift()("",5);
await settle();
assert.deepEqual(isolated,[4,undefined,5]);
isolatedWatch.stop();
globalThis.BroadcastChannel=Channels;
let wakes=0;
peer.onmessage=()=>wakes++;
unrelated.onmessage=()=>assert.fail("unrelated environment woke");
const subjectRead={kind:"host",name:"work",phase:"before"};
globalThis.fetch=async()=>Response.json({error:"busy"},{status:409});
await assert.rejects(restored.api("accept/read",subjectRead),/busy/);
await assert.rejects(restored.api("accept/current",subjectRead),/busy/);
globalThis.fetch=async()=>Response.json({error:"drift",changed:true},{status:409});
await assert.rejects(restored.api("accept/read",{...subjectRead,kind:"vm"}),/drift/);
await assert.rejects(restored.api("accept/read",subjectRead),/drift/);
await settle();
assert.equal(wakes,1);
await assert.rejects(restored.api("accept/current",subjectRead),/drift/);
globalThis.fetch=async()=>Response.json({changed:true});
await restored.api("accept/read",subjectRead);
globalThis.fetch=async()=>Response.json({});
await restored.api("accept/read",subjectRead);
await settle();
assert.equal(wakes,3);
peer.close();
unrelated.close();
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
assert.equal(preferExisting({listeners:[],notice:""}),false);
assert.equal(preferExisting({listeners:[{value:"local"}],notice:""}),true);
assert.equal(preferExisting({listeners:[],notice:"使用自定义脚本"}),true);
assert.equal(shouldMeasure(true,false),false);
assert.equal(shouldMeasure(true,true),true);
assert.equal(shouldMeasure(false,false),true);
assert.equal(hostAction(hostPlan),"deploy");
assert.equal(hostAction({...hostPlan,action:"reserve"}),"reserve");
assert.throws(()=>hostAction({...hostPlan,action:"reserve",maintenance:true}));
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
assert.deepEqual(vmStatusRequest("demo","first"),{env:"demo",ticket:"first"});
assert.deepEqual(vmStatusRequest("demo"),{env:"demo"});
for (const state of ["failed","action_required"]) {
  assert.equal(vmRetry({state,retry:"home"}),undefined);
  assert.equal(vmRetry({state}),"resume");
  assert.equal(vmRetry({state,deployed:true,retry:"rebind",rebind_error:"未启动"}),"rebind");
  fields.set("create",String(vmRetry({state,retry:"create"})==="create"));
  assert.equal((await deploymentRequest(fields)).create,true);
}
assert.equal(vmRetry({state:"complete",deployed:true}),"rebind");
assert.equal(request.subscription,"current");
for (const create of [true,false]) {
  fields.set("create",String(create));
  assert.deepEqual(await deploymentRequest(fields),{...request,create});
}
fields.delete("create");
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
pair.set("protocol","vless");
pair.set("pbk","demo");
pair.set("vision","on");
pair.delete("password");
assert.deepEqual((await deploymentRequest(pair)).landing,{type:"vless",server:"relay.example",port:1080,tls:true,
  "reality-opts":{"public-key":"demo","short-id":""},"client-fingerprint":"chrome",flow:"xtls-rprx-vision"});
pair.delete("pbk");
pair.set("tls","on");
assert.equal((await deploymentRequest(pair)).landing.flow,"xtls-rprx-vision");
pair.delete("vision");
assert.equal((await deploymentRequest(pair)).landing.flow,undefined);
pair.set("sid","12");
await assert.rejects(deploymentRequest(pair),/Reality 公钥/);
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
const installedHost = {...staleDefault,ready:true,default:false,checks:{cli:true,app:true}};
for (const last of [{state:'failed'},{state:'action_required'},{state:'running'},{state:'idle',record_error:true}]) {
  assert.equal(canChangeHostHandler({...installedHost,last}),false);
  assert.equal(canChangeHostHandler({...installedHost,last,ready:false,default:true}),true);
}
for (const state of ['idle','complete']) assert.ok(canChangeHostHandler({...installedHost,last:{state}}));

const repairable = {...installedHost,ready:false,saved:true,resume:true,installHint:"离线修复",last:{state:"complete"}};
assert.equal(hostNeedsDeployment(repairable),false);
assert.equal(hostNeedsDeployment({...repairable,missing:["Claude Code"]}),true);
assert.equal(hostNeedsDeployment({...repairable,last:{state:"failed"}}),true);
assert.equal(hostNeedsDeployment({...repairable,retired:true,last:{state:"failed"}}),false);
assert.equal(hostNeedsDeployment({...repairable,missing:["Chrome"],last:{record_error:true}}),false);
assert.equal(hostNeedsDeployment({...repairable,saved:false}),true);

const work = {...installedHost,saved:true,launcher:"/example/claude-work",last:{state:"complete"}};
const proof = {revision:0,problem:"",items:[...localChecks, ...["主机应用与命令","专用入口","专用资料与账号目录"].map(title=>({title,state:"pass"})),
  {title:"Chrome 实际启动参数",state:"untested"}],
  checks:Object.fromEntries("account app cli entry network listener group mode reject tun ipv6 webrtc".split(" ").map(key=>[key,true]))};
assert.equal(hostLaunchIssue(work,proof),"");
assert.equal(hostLaunchIssue({...work,last:{state:"idle"}},{...proof,checks:{...proof.checks,core_file:null,dns_ipv6:null}}),"");
for (const change of [{launcher:" "},{launcher:undefined},{saved:false},{ready:false},{kind:"ny"},{retired:true},
  {last:{state:"failed"}},{last:{state:"action_required"}},{last:{state:"complete",record_error:true}}])
  assert.ok(hostLaunchIssue({...work,...change},proof));
for (const key of Object.keys(proof.checks)) for (const value of [false,null,undefined])
  assert.ok(hostLaunchIssue(work,{...proof,checks:{...proof.checks,[key]:value}}),key);
for (const item of proof.items) for (const state of ["unknown","fail",undefined])
  assert.ok(hostLaunchIssue(work,{...proof,items:proof.items.flatMap(i=>i!==item?[i]:state?[{...i,state}]:[])}),item.title);
for (const bad of [undefined,{},previousExit("host/work"),{...proof,revision:undefined},{...proof,problem:"drift"}])
  assert.ok(hostLaunchIssue(work,bad));
assert.equal(hostNeedsDeployment({...repairable,missing:["Claude Code"],installHint:"请核对 CLAUDE_BIN"}),false);
assert.match(hostExitStatus(undefined,previousExit("host/work")),/历史/);
assert.match(hostExitStatus({ipv4State:"fail"}),/IPv4 未通过/);
assert.match(hostExitStatus({ipv4State:"pass",ipv6State:"unknown"}),/IPv6 无法确认/);
assert.match(hostExitStatus({ipv4State:"pass",ipv6State:"fail"}),/IPv6 可达/);
assert.match(hostExitStatus({ipv4State:"pass",location_mismatch:true}),/地区查询 IP 不符/);
assert.match(hostExitStatus({ipv4State:"pass",ipv6State:"observed",online:true}),/本次实测/);

// Verify NY read-only priority, coexistence switching, return-to-selection and isolation invariants.
import { mkdtempSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { pathToFileURL } from "node:url";
const localSource = readFileSync(new URL("./Local.tsx", import.meta.url), "utf8");
assert.match(localSource,/readAt:latest.revision===revision && !error \? latest.readAt : ""/);
assert.match(localSource,/const showing = .*&& !!readAt;/);
assert.match(localSource,/showing && current && <Detail key=\{current.kind\+":"\+current.name\}/);
const consoleCss = readFileSync(new URL("./Console.module.css", import.meta.url), "utf8");
assert.ok(!localSource.includes("css.original"), "NY must render as a full host home instead of a collapsed details block");
assert.ok(!/^\.original\b/m.test(consoleCss), "Remove legacy collapsed .original details styles");
assert.ok(!html.includes("Console-module_original"), "Rebuilt panel must not keep legacy collapsed NY details styling");
assert.ok(!localSource.includes("css.hostRow") && !localSource.includes("css.hostSwitcher") && !localSource.includes("css.hostPicker"), "Host multi-environment entry must use unified environment cards instead of list or pill switcher");
assert.ok(!/^\.(?:hostSwitcher|switcherItem|hostPicker|hostPickerList|rowTag|hostCardFoot|hostCardFootNote|hostCardActiveDot)\b/m.test(consoleCss), "Remove obsolete host switcher, list and duplicate footnote styles");
assert.ok(/^\.hostRow\b/m.test(consoleCss), "Shared .hostRow styles for other pages must remain intact");
assert.ok(!html.includes("Console-module_hostSwitcher") && !html.includes("Console-module_hostPicker") && !html.includes("Console-module_hostCardFootNote"), "Rebuilt panel must not keep obsolete switcher, list or duplicate footnote styles");
assert.ok(html.includes("Console-module_nyOverview") && html.includes("Console-module_hostDeck") && html.includes("Console-module_hostCard"), "Rebuilt panel must include NY home view and unified host card styles");
assert.equal((localSource.match(/<HostCards\b/g) || []).length, 1, "Local must mount one unified HostCards selector");
const stateMatch = localSource.match(/const state = \(h: Host\) =>[\s\S]*?;\n/);
const scrollMatch = localSource.match(/export const shouldResetHostScroll = [^\n]+/);
const helperMatch = localSource.match(/export function resolveHostView[\s\S]*?\n\}(?=\n)/);
const cardHelperMatch = localSource.match(/export function describeHostCard\(h: Host\)[\s\S]*?\n\}(?=\n)/);
assert.ok(stateMatch && scrollMatch && helperMatch && cardHelperMatch, "Host state, scroll reset, view and card helpers must exist in Local.tsx");
const helperDir = mkdtempSync(join(tmpdir(), "asvm-local-check-"));
const panelUrl = pathToFileURL(fileURLToPath(new URL("./panel.js", import.meta.url))).href;
let resolveHostView, describeHostCard, shouldResetHostScroll;
try {
  const helperFile = join(helperDir, "hostHelpers.ts");
  writeFileSync(helperFile, [
    `import { hostDeploymentComplete, hostNeedsDeployment } from ${JSON.stringify(panelUrl)};`,
    "type Host = any;",
    stateMatch[0],
    scrollMatch[0],
    cardHelperMatch[0],
    helperMatch[0],
  ].join("\n\n") + "\n");
  ({ resolveHostView, describeHostCard, shouldResetHostScroll } = await import(pathToFileURL(helperFile).href));
} finally {
  rmSync(helperDir, { recursive: true, force: true });
}

const nyReady = {kind:"ny", name:"ny", saved:true, ready:true, resume:false, default:false, online:null, checks:{}};
const nyUnready = {...nyReady, ready:false};
const nyUnsaved = {...nyReady, saved:false, ready:false};
const workReady = {kind:"managed", name:"work", saved:true, ready:true, resume:true, default:false, online:null, checks:{}, last:{state:"complete"}};
const workPending = {...workReady, name:"work-2", ready:false, last:{state:"failed"}};
const view = (hosts, options = {}) => resolveHostView(hosts, {
  selected:"", statusName:undefined, running:false, editing:false, adding:false, needsDeployment:hostNeedsDeployment, ...options
});

assert.equal(view(undefined).configuring, false);
assert.equal(view([]).creating, true);
assert.equal(view([]).configuring, true);

const nyOnly = view([nyReady]);
assert.equal(nyOnly.current, nyReady);
assert.equal(nyOnly.creating, false);
assert.equal(nyOnly.configuring, false);
assert.deepEqual(nyOnly.ordered, [nyReady]);

const nyAdding = view([nyReady], {adding:true});
assert.equal(nyAdding.creating, true);
assert.equal(nyAdding.configuring, true);
assert.equal(nyAdding.current, nyReady);
assert.equal(view([nyReady], {editing:true}).configuring, false);

const coexist = view([nyReady, workReady]);
assert.equal(coexist.current, workReady);
assert.deepEqual(coexist.ordered, [workReady, nyReady]);
assert.equal(coexist.configuring, false);

const switchedToNy = view([nyReady, workReady], {selected:"ny"});
assert.equal(switchedToNy.current, nyReady);
assert.equal(switchedToNy.configuring, false);
assert.equal(view([nyReady, workReady], {selected:"ny", adding:true}).current, nyReady);
assert.equal(view([nyReady, workReady], {selected:"ny", editing:true}).configuring, false);
assert.equal(view([nyReady, workReady], {selected:"missing"}).current, undefined);
for (const hosts of [[],[workPending],[nyReady,workPending]]) {
  const missing=view(hosts,{selected:"missing",editing:true,statusName:"work-2"});
  assert.equal(missing.current,undefined);
  assert.equal(missing.configuring,false);
}

const resumePriority = view([nyReady, workReady, workPending], {statusName:"work-2"});
assert.equal(resumePriority.current, workPending);
assert.equal(view([nyReady, workReady, workPending], {statusName:"work-2", editing:true}).configuring, true);
assert.equal(view([nyReady, workReady, workPending], {statusName:"work-2", editing:true}).creating, false);
assert.equal(view([nyReady, workReady, workPending]).current, undefined);
assert.deepEqual(view([nyReady, workReady, workPending]).ordered, [workReady, workPending, nyReady]);
assert.equal(view([nyReady, workReady, workPending], {selected:"ny", statusName:"work-2"}).current, nyReady);

for (const hosts of [[], [nyReady], [nyReady, workPending]]) {
  assert.equal(view(hosts, {running:true, adding:true, editing:true, statusName:"work-2"}).configuring, false);
}
for (const ny of [nyReady, nyUnready, nyUnsaved]) {
  assert.equal(canChangeHostHandler(ny), false);
  assert.equal(hostNeedsDeployment(ny), false);
  assert.ok(hostLaunchIssue(ny, proof));
}
assert.equal(shouldResetHostScroll(false, true), true);
assert.equal(shouldResetHostScroll(true, true), false);
assert.equal(shouldResetHostScroll(false, false), false);
assert.equal(shouldResetHostScroll(true, false), false);

const longName = "team-production-us-east-alpha-01";
assert.equal(longName.length, 32);
const nyCard = describeHostCard({...nyReady, launcher:"/secret/path/ny", port:42123, exit:{egress_ip:"198.51.100.7"}});
assert.equal(nyCard.title, "原装 NY");
assert.equal(nyCard.kindLabel, "原装环境");
assert.equal(nyCard.readonly, true);
assert.equal(nyCard.isDefault, false);
assert.equal(nyCard.tone, "ready");
assert.equal(nyCard.attention, false);
assert.equal(nyCard.status, "已识别入口");
assert.equal("footNote" in nyCard, false);
assert.equal(describeHostCard(nyUnready).attention, true);
assert.equal(describeHostCard(nyUnready).status, "入口待核对");
assert.equal(describeHostCard(nyUnsaved).attention, true);
assert.equal(describeHostCard(nyUnsaved).status, "配置待核对");

const readyCard = describeHostCard({...workReady, name:longName, default:true, launcher:"/Users/secret/bin/claude", port:42888});
assert.equal(readyCard.title, longName);
assert.equal(readyCard.kindLabel, "受管环境");
assert.equal(readyCard.readonly, false);
assert.equal(readyCard.isDefault, true);
assert.equal(readyCard.tone, "ready");
assert.equal(readyCard.attention, false);
assert.equal(readyCard.status, "上次部署完成");
assert.equal(readyCard.actionLabel, "进入查看");
assert.ok(!/支持启动|可启动/.test(readyCard.summary + " " + readyCard.actionLabel), "Ready card must not promise launch without live foreground proof");
assert.match(describeHostCard({...workReady, external:true}).summary, /引用已有专用代理/);

const pendingCard = describeHostCard(workPending);
assert.equal(pendingCard.tone, "attention");
assert.equal(pendingCard.attention, true);
assert.equal(pendingCard.status, "部署未完成");
assert.equal(pendingCard.actionLabel, "查看并继续");

const blockedPending = describeHostCard({...workPending, resume:false});
assert.equal(blockedPending.tone, "attention");
assert.equal(blockedPending.actionLabel, "查看详情");
assert.ok(!/继续/.test(blockedPending.summary + " " + blockedPending.actionLabel), "Non-resumable incomplete host must not promise resume");

const blockedUnsaved = describeHostCard({...workReady, name:"draft-blocked", saved:false, ready:false, resume:false, last:{state:"idle"}});
assert.equal(blockedUnsaved.status, "待继续");
assert.equal(blockedUnsaved.actionLabel, "查看详情");
assert.ok(!/继续/.test(blockedUnsaved.summary + " " + blockedUnsaved.actionLabel), "Non-resumable unsaved host must not promise resume");

const blockedUnready = describeHostCard({...workReady, name:"check-only", ready:false, installHint:"请在维护中离线修复"});
assert.equal(blockedUnready.status, "入口待核对");
assert.equal(blockedUnready.actionLabel, "查看核对项");
assert.ok(!/继续/.test(blockedUnready.summary + " " + blockedUnready.actionLabel), "Non-resumable unready host must not promise resume");

const recordErrCard = describeHostCard({...workReady, name:"broken", ready:false, last:{state:"idle", record_error:true}});
assert.equal(recordErrCard.tone, "error");
assert.equal(recordErrCard.attention, true);
assert.equal(recordErrCard.status, "部署记录异常");
assert.ok(!/继续/.test(recordErrCard.summary + " " + recordErrCard.actionLabel));

const retiredCard = describeHostCard({...workReady, name:"old", ready:false, retired:true, last:{state:"idle"}});
assert.equal(retiredCard.tone, "retired");
assert.equal(retiredCard.attention, false);
assert.equal(retiredCard.status, "入口已移除");
assert.ok(!/可恢复|离线恢复/.test(retiredCard.summary + " " + retiredCard.actionLabel), "Retired card must not guarantee recovery");

const unsavedCard = describeHostCard({...workReady, name:"draft", saved:false, ready:false, last:{state:"idle"}});
assert.equal(unsavedCard.tone, "attention");
assert.equal(unsavedCard.attention, true);
assert.equal(unsavedCard.status, "待继续");
assert.equal(unsavedCard.actionLabel, "查看并继续");

for (const card of [nyCard, readyCard, pendingCard, blockedPending, blockedUnsaved, blockedUnready, recordErrCard, retiredCard, unsavedCard]) {
  const joined = [card.title, card.kindLabel, card.status, card.summary, card.actionLabel].join(" ");
  assert.ok(!/\/secret\/|\/Users\/|42123|42888|198\.51\.100|在线|已联网|纽约|东京|支持启动/.test(joined), "Card copy must never leak paths/ports/IPs, promise launch, or fabricate online/geo state");
}

rememberExit("host/ny", {egress_ip:"198.51.100.7", timezone:"America/New_York", meta:{country:"US", city:"New York"}}, "上次实测");
assert.equal(previousExit("host/ny").egress_ip, "198.51.100.7");
assert.equal(previousExit("host/work").egress_ip, "192.0.2.1");
console.log("PASS · host launch proof, focus invalidation, incomplete installs, historical IP, NY home view, unified host cards and isolation");

const offlineChecks={vm:{status:"stopped"},vm_agent:{status:"info"},tunnel_agent:{status:"info"}};
assert.equal(counts(offlineChecks,Object.keys(offlineChecks)), "0 / 3 项通过 · 3 项未检测");
assert.match(counts(offlineChecks,["absent"]),/1 项未知/);

// Revocation changes module state, so exercise it after all writable cases.
globalThis.fetch=async path=>path.endsWith("/status")
  ? Response.json({environment:"revoked",checks:{vm:{status:"pass"}},panel:{writable:true}})
  : Response.json({error:"write_forbidden"},{status:403});
const revoked=createPanel("revoked",false);
await revoked.refresh();
assert.equal(revoked.getSnapshot().canControl,true);
await revoked.getSnapshot().setAutoEgress(true);
assert.equal(revoked.getSnapshot().probeError,"write_forbidden");
assert.equal(revoked.getSnapshot().canControl,false);
revoked.dispose();
console.log("PASS · stopped check counts and control revocation");
