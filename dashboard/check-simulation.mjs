// A fresh module graph is needed because api.ts fixes the page mode at first import.
import assert from "node:assert/strict";
import {mock} from "node:test";
import {demoEnv as env, firstExample, landingExample} from "./simulation.js";
import {deploymentRequest, vmAction} from "./request.ts";
import {vmProgress} from "./vmProgress.ts";

globalThis.document = {
  querySelector(selector) {
    assert.equal(selector,'meta[name="panel-mode"]');
    return {content:"simulation"};
  }
};
const touched=[];
for (const name of ["location","history","sessionStorage","localStorage","BroadcastChannel","fetch"]) {
  Object.defineProperty(globalThis,name,{get(){ touched.push(name); throw new Error(name); }});
}
const api = await import("./api.ts");
const {createPanel, rememberExit, previousExit} = await import("./panel.js");
mock.timers.enable({apis:["setTimeout","setInterval","Date"],now:Date.UTC(2026,1,1)});
const tick = async ms => { mock.timers.tick(ms); await new Promise(resolve=>setImmediate(resolve)); };
const call = (path,body={})=>api.api(path,body);
async function delayed(path,body,ms=650) {
  const result=call(path,body);
  await tick(ms);
  return result;
}

assert.equal(api.writeToken,"");
api.forgetToken();
assert.equal(api.evidenceChannel({env}),null);
for (const path of ["maintenance/apply","local/measure","checkup/apply","unknown","panel/other"])
  await assert.rejects(call(path,{env}),/模拟演练范围/);
await assert.rejects(call("clients/nodes",{client:"party",secret:"test"}));
await assert.rejects(call("status",{env:"other"}));
assert.deepEqual(await api.instances(),[]);
const clients=(await call("clients")).clients;
assert.deepEqual(clients.map(c=>c.value),["party","flclash"]);
const [verge]=(await call("catalog")).subscriptions;

const ledger = {state:"running",steps:[
  {id:"catalog",state:"complete"}, {id:"preview",state:"skipped"},
  {id:"apps",state:"running",message:"第一行\n正在安装\n"}, {id:"verify",state:"pending"}
]};
const reading = vmProgress(ledger,false);
assert.equal(reading.detail,"正在安装");
assert.equal(reading.count,2);
assert.equal(reading.current,2);
assert.equal(reading.playing,true);
assert.deepEqual(vmProgress(ledger,true),{...reading,playing:false});
assert.equal(vmProgress({...ledger,record_error:true},false).playing,false);
assert.equal(vmProgress({...ledger,steps:ledger.steps.slice(0,2)},false),null);
for (const state of ["failed","action_required"]) {
  assert.equal(vmProgress({...ledger,state},false),null);
  const stopped=vmProgress({state,steps:[{id:"apps",state,message:"停止原因"}]},false);
  assert.equal(stopped.playing,false);
  assert.equal(stopped.stopped,true);
  assert.equal(stopped.current,2);
}

async function setup(source,rebind=false) {
  const fields=new FormData();
  fields.set("env",env);
  fields.set("landing-link",landingExample);
  if (rebind) fields.set("rebind","true");
  if (source==="vps") fields.set("first-link",firstExample);
  else if (source==="verge") {
    fields.set("subscription",verge.id);
    fields.set("node",verge.nodes[0]);
  } else {
    fields.set("client",source);
    fields.set("node",(await call("clients/nodes",{client:source})).nodes[0].value);
  }
  return deploymentRequest(fields);
}
async function deploy(source,rebind=false) {
  const request=await setup(source,rebind);
  const {egress_ip,timezone,proof}=await delayed("measure",request);
  const plan=await delayed("prepare",{...request,seen_exit:{egress_ip,timezone,proof}});
  assert.equal(vmAction(plan),rebind?"maintenance":"deploy");
  if (rebind) await assert.rejects(call("run",{ticket:plan.ticket,maintenance:false}));
  assert.deepEqual(await call("run",{ticket:plan.ticket,maintenance:rebind}),{env});
  const seen=new Set();
  for (let t=0;t<20000;t+=1000) {
    const status=await call("status",{env});
    assert.equal(status.state,"running");
    const progress=vmProgress(status,false);
    assert.equal(progress.current,[0,0,0,0,1,1,1,2,3][progress.count]);
    assert.equal(progress.playing,true);
    seen.add(status.steps.find(s=>s.state==="running").id);
    await tick(1000);
  }
  assert.deepEqual([...seen],["catalog","preview","first_hop","prepare","create","network","egress","apps","verify"]);
  const complete=vmProgress(await call("status",{env}),false);
  assert.equal(complete.playing,false);
  assert.equal(complete.count,9);
  const [vm]=await api.instances();
  assert.equal(vm.env,env);
  assert.equal(vm.state,"complete");
  assert.equal(vm.deployed_version,"2.1.332");
}
for (const source of ["party","flclash","verge","vps"]) {
  api.resetSimulation();
  await deploy(source);
}
await deploy("party",true);
for (const [scenario,tone] of [["","pass"],["tunnel","unknown"],["exit","fail"],["firefox","fail"],["","pass"]]) {
  api.simulation.setFault(scenario);
  const panel=createPanel(env,false);
  await panel.refresh();
  await tick(0);
  const checking=panel.getSnapshot().inspect();
  await tick(0);
  for (let step=0;step<3;step++) await tick(1500);
  await checking;
  const result=panel.getSnapshot().inspection;
  assert.equal(result.tone,tone,result.note);
  if (scenario==="exit") {
    assert.ok(result.exit.status==="fail" && !result.audit);
    assert.equal(result.stage,1);
    assert.equal(result.ready,undefined);
    assert.deepEqual(result.results,["启动核验已失效"]);
  }
  if (scenario==="firefox") {
    assert.equal(result.audit.webrtc.state,"fail");
    await tick(5000);
    const current=panel.getSnapshot().inspection;
    assert.equal(current.tone,"fail");
    assert.ok(!current.stale,"Firefox failure must stay current after the summary poll");
    assert.equal(panel.getSnapshot().readiness.item.checked_at,current.ready);
  }
  if (scenario==="tunnel") assert.equal(panel.getSnapshot().local.checks.tunnel_listener.status,"fail");
  panel.dispose();
}
for (const op of ["stop","start"]) {
  assert.equal((await call("panel/vm/"+op,{env})).operation.state,"running");
  await tick(1500);
  assert.equal((await call("panel/operation",{env})).operation.state,"succeeded");
  assert.equal((await call("panel/status",{env})).checks.vm.status,op==="stop"?"stopped":"pass");
}
assert.deepEqual(await call("terminal",{kind:"vm",name:env,confirmed:true}),{opened:true,preview:true});
rememberExit("vm/"+env,{egress_ip:"192.0.2.42"},"test");
assert.equal(previousExit("vm/"+env),undefined);
const before=api.simulation;
const old=call("panel/egress",{env});
api.resetSimulation();
await assert.rejects(old,{name:"AbortError"});
await assert.rejects(before.post("/api/instances",{}),{name:"AbortError"});
const measuring=call("measure",await setup("party"));
api.resetSimulation();
await assert.rejects(measuring,{name:"AbortError"});
await tick(25000);
assert.deepEqual(await api.instances(),[]);
assert.deepEqual(touched,[]);
mock.timers.reset();
console.log("PASS · simulation isolation, four first hops, rebind, faults, controls and cancellation");
