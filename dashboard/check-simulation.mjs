// A fresh module graph is needed because api.ts fixes the page mode at first import.
import assert from "node:assert/strict";
import {mock} from "node:test";
import {demoEnv as env, firstExample, landingExample} from "./simulation.js";
import {deploymentRequest, hostAction, vmAction} from "./request.ts";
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

api.resetSimulation(true);
const status=()=>call("local/status");
async function access() {
  const info=await call("local/access");
  assert.equal(info.ruleOrder,false,"正常主机演练不应提示修改真实规则顺序");
  return info;
}
const run=({ticket,maintenance,package:pkg},confirm_exit)=>call("local/run",{ticket,maintenance,package:pkg,confirm_exit});
async function rejected(path,body) {
  const check=assert.rejects(call(path,body),/模拟演练范围/);
  await tick(650);
  await check;
}
assert.equal(api.writeToken,"");
assert.equal(api.evidenceChannel({name:env}),null);
assert.deepEqual(await call("local/list"),{hosts:[]});
assert.equal((await access()).dependencies,false);
for (const path of ["instances","measure","run","panel/status","terminal","maintenance/apply","accept/read",
                    "local/verify","local/checks","local/link","local/unknown"])
  await rejected(path,{env});
const [{value:listener}]=(await access()).listeners;
const connect={listener,name:env,confirmed:true};
for (const change of [{name:"other"},{listener:"other"},{confirmed:false},{secret:"test"}])
  await rejected("local/connect",{...connect,...change});
const oldPlan=await delayed("local/connect",connect);
const connecting=call("local/connect",connect);
api.resetSimulation(true,true);
await assert.rejects(connecting,{name:"AbortError"});
assert.equal((await access()).dependencies,true);
await rejected("local/connect",connect);
const install=await call("local/preview",{dependencies:true});
assert.equal(hostAction(install),"install");
await assert.rejects(run({...install,package:"other"}));
await run(install);
assert.equal((await status()).state,"running");
await tick(3000);
assert.equal((await status()).state,"idle");
assert.equal((await access()).dependencies,false);
const current=await delayed("local/connect",connect);
assert.equal(hostAction(current),"deploy");
assert.notEqual(oldPlan.ticket,current.ticket);
await rejected("local/cancel",{ticket:oldPlan.ticket});
await assert.rejects(run(oldPlan,oldPlan.egress_ip));
await assert.rejects(run(current,"192.0.2.99"));
await run(current,current.egress_ip);
assert.equal((await status()).state,"running");
await tick(4000);
assert.equal((await status()).state,"complete");
await assert.rejects(run(current,current.egress_ip));

const form={...await setup("verge"),resume:false};
api.resetSimulation();
assert.equal(api.simulation.host,true);
assert.equal((await status()).state,"idle");
assert.deepEqual((await call("local/options",{automatic:true})).subscriptions,[verge]);
for (const change of [{env:"other"},{node:"other"},{subscription:"other"},{mounts:["other"]},
  {landing:{...form.landing,password:"test"}},{landing_import:"test"},{first_hop:form.landing}])
  await rejected("local/measure",{...form,...change});
const pending=call("local/measure",form);
api.resetSimulation();
await assert.rejects(pending,{name:"AbortError"});
const prior=await delayed("local/measure",form);
const preparing=call("local/prepare",{...form,seen_exit:prior});
api.resetSimulation();
await assert.rejects(preparing,{name:"AbortError"});
for (const source of ["verge","vps"]) {
  api.resetSimulation();
  const request={...await setup(source),resume:false};
  const {egress_ip,timezone,proof}=await delayed("local/measure",request);
  const preview={...request,seen_exit:{egress_ip,timezone,proof}};
  await rejected("local/prepare",{...preview,seen_exit:{egress_ip,timezone,proof:prior.proof}});
  await rejected("local/prepare",{...preview,resume:true});
  const cancelled=await delayed("local/prepare",preview);
  await call("local/cancel",{ticket:cancelled.ticket});
  await assert.rejects(run(cancelled));
  const add=await delayed("local/prepare",preview);
  assert.equal(hostAction(add),"maintenance");
  await assert.rejects(run({...add,maintenance:false}));
  await run(add);
  assert.equal((await status()).state,"running");
  await tick(3000);
  assert.equal((await status()).reload_required,true);
  await rejected("local/prepare",preview);
  const publish=await delayed("local/prepare",{...preview,resume:true});
  assert.equal(hostAction(publish),"deploy");
  await run(publish);
  assert.equal((await status()).steps[0].state,"running");
  await tick(4000);
  const receipt=await status();
  assert.equal(receipt.state,"complete");
  assert.equal(receipt.name,env);
  assert.ok(receipt.message.includes(egress_ip));
  assert.ok(receipt.steps.every(step=>step.state==="complete"));
}
rememberExit("host/"+env,prior,"test");
assert.equal(previousExit("host/"+env),undefined);
api.resetSimulation(false);
assert.deepEqual(await api.instances(),[]);
await rejected("local/access",{});
assert.deepEqual(touched,[]);
mock.timers.reset();
console.log("PASS · VM and host isolation, first hops, dependencies, connect, reload, receipts, faults and cancellation");
