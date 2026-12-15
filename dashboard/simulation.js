// Page-local rehearsals. All addresses are reserved for documentation.
export const demoEnv = "sandbox-demo";
export const firstExample = "http://192.0.2.12:8080";
export const landingExample = "socks5://198.51.100.20:1080";

// An unmount can send its cancel after the next round has already started.
let hostSequence = 0;

export function createSimulation(host = false, dependencies = false) {
  const env = demoEnv;
  let fault = "";
  let lifetime = new AbortController();
  const timezone = "Asia/Tokyo";
  const expected = {ip:"203.0.113.42", timezone};
  const meta = {country:"JP", city:"东京", org:"AS64496 Example Network", loc:"35.6762,139.6503"};
  const measured = {egress_ip:expected.ip, timezone, meta, proof:"demo-measurement"};
  const clients = [{value:"party", label:"Clash Party"}, {value:"flclash", label:"FlClash"}];
  const nodes = {
    party:[{value:"party-1",label:"东京 · 青空 01"}, {value:"party-2",label:"大阪 · 晴海 02"}],
    flclash:[{value:"fl-1",label:"东京 · 星野 01"}, {value:"fl-2",label:"横滨 · 海风 02"}],
  };
  const verge = {id:"demo-verge", label:"Clash Verge · 示例订阅", nodes:["东京 · 白云 01","大阪 · 白云 02"]};
  const stages = [
    [1800,"catalog","检查首跳节点","读取模拟客户端中的具体节点"],
    [3600,"preview","核对部署配置和维护许可","检查实例名、端口和只读挂载"],
    [5500,"first_hop","实测宿主首跳","核对首跳规则和新连接"],
    [7900,"prepare","准备客机首启材料","核对系统镜像和工具校验值"],
    [10400,"create","创建或复用 VM 并启动反向隧道","启动虚拟机并建立反向隧道"],
    [12500,"network","验证防火墙并配置客机网络","检查防火墙、DNS 和 IPv6 隔离"],
    [14500,"egress","复查首跳并验证客机出口和时区","核对东京出口和客机时区"],
    [17900,"apps","部署客机应用","Firefox · 配置浏览器环境\nClaude Code · 安装命令行工具"],
    [20000,"verify","验收 VM 环境","启动条件 · 核验网络与隔离\n客机环境 · 核验 Claude Code 2.1.332"],
  ];
  const now = () => new Date(Date.now()).toISOString();
  let started = null, running = false, generation = 0, auto = false;
  let chosen = null, planned = null, last = null, stamp, operation = null;
  const done = () => started !== null && Date.now() - started >= 20000;
  const unavailable = () => !running || fault==="tunnel";
  const verification = () => ({
    readiness:unavailable() && running ? "failed" : stamp ? "ready" : "unverified",
    checked_at:stamp, expired:false,
  });
  function progress() {
    const elapsed = Date.now() - started;
    const active = stages.findIndex(([end]) => elapsed < end);
    return {
      env, state:started===null ? "idle" : done() ? "complete" : "running",
      deployed:done(), managed:true, login:"pending", ...verification(),
      ...(done() && {verified_at:new Date(started+20000).toISOString(), deployed_version:"2.1.332"}),
      steps:started===null ? [] : stages.map(([,id,label,message],i) => {
        const state = active===-1 || i<active ? "complete" : i===active ? "running" : "pending";
        return {id,label,state,message:state==="pending" ? "" : state==="complete" ? "已通过。" : message};
      }),
    };
  }
  function lifecycle() {
    if (operation?.state==="running" && Date.now()-Date.parse(operation.started_at)>=1100) {
      const start = operation.action==="vm_start";
      running = start;
      const failed = start && fault==="tunnel";
      operation = {...operation,finished_at:now(),state:failed?"failed":"succeeded",error:failed?"tunnel_timeout":null};
    }
    return {operation,generation,external_lock:false};
  }
  function status() {
    const life = lifecycle();
    const pass = (value, extra={}) => ({status:"pass",value,...extra});
    const checks = {
      vm:pass("Running"), vm_agent:pass("running",{pid:3162}), host_proxy:pass("reachable"),
      tunnel_agent:pass("running",{pid:3163}), tunnel_listener:pass("listening"),
      firewall:pass("verified",{note:"rules_only_no_fault_drill"}),
      "nftables.service":pass("active"), "systemd-networkd.service":pass("active"), "mihomo.service":pass("active"),
      clash_rules:pass("matched",{mode:"rule",position:1,route:[chosen,"模拟落地"]}),
      clash_connections:pass(2,{routes:[{count:2,route:chosen+" → 模拟落地"}]}),
      guest_tz:pass("matched",{expected_tz:timezone,system_tz:timezone,reviewer_tz:timezone,browser_script_tz:timezone,
        expected_offset:"+0900",system_offset:"+0900",reviewer_offset:"+0900"}),
      guest_locale:pass("matched",{lang:"en_US.UTF-8",lc_all:"en_US.UTF-8",generated:true,loadable:true}),
      dns_isolation:pass("confined",{nameservers:["127.0.0.1"],resolved_state:"inactive/disabled"}),
      ipv6_isolation:pass("disabled",{sysctl_disabled:true,global_addrs:0,default_routes:0}),
      systemd_hardening:pass("hardened",{nftables_persist:true,networkd_requires_nftables:true}),
      mount_boundary:pass("no_mounts",{configured_count:0,mounted_count:0,unexpected_rw:[],missing:[],extra:[]}),
      claude_binary:pass("executable"), claude_env_hygiene:pass("clean",{anthropic_base_url_present:false,proxy_vars_present:[]}),
      guest_fonts:{status:"info",value:"none",sc_hits:[],vendor_hits:[],tc_hits:[]},
      browser:{status:"info",value:"inactive"},
    };
    if (!running) {
      for (const id of Object.keys(checks)) checks[id]={status:"not_run",value:"not_run"};
      checks.vm={status:"stopped",value:"Stopped"};
    } else if (fault==="tunnel") {
      checks.tunnel_agent={status:"fail",value:"unloaded"};
      checks.tunnel_listener={status:"fail",value:"not_listening"};
      checks.clash_connections={status:"not_run",value:0};
      stamp=undefined;
    }
    return {environment:env,checked_at:now(),checks,...life,last_egress:last,
      panel:{generation,current_generation:generation,writable:true,auto_egress:auto}};
  }
  function exit() {
    const mismatch = fault==="exit";
    if (mismatch || unavailable()) stamp=undefined;
    last = {expected,checked_at:now(),generation,meta,purity:{status:"unconfigured",reason:"reputation_unconfigured"},
      status:mismatch || unavailable() ? "fail" : "pass", reachability:unavailable() ? "unreachable":"reachable",
      reason:unavailable() ? "connect_failed" : mismatch ? "mismatch":"matched",
      actual:unavailable() ? null : mismatch ? {ip:"198.51.100.23",timezone} : expected};
    return last;
  }
  function firefox(stun) {
    const leak = stun && fault==="firefox";
    const webrtc = !stun ? {state:"unknown",title:"仅本地检查",detail:"未模拟公网 STUN。"} :
      leak ? {state:"fail",title:"发现 IP 候选",detail:"模拟候选地址 192.0.2.18，与预期出口不同。"} :
      {state:"pass",title:"未发现 IP 候选",detail:"模拟 UDP 隔离生效，WebRTC 未暴露地址。"};
    const signals = [
      ["timezone",24,timezone],["language",18,"en-US, en"],["fonts",14,"无"],["vendorFonts",10,"无"],
      ["webrtcLeak",10,webrtc.title],["cnBrowser",8,"Firefox"],["deviceVendor",6,"无"],
      ["intlLocale",4,"en-US"],["timezoneOffset",3,"UTC+09:00"],["emoji",3,"Linux"],
    ].map(([id,weight,raw]) => {
      const rtc = id==="webrtcLeak";
      return {id,weight,raw,status:!rtc ? "clear" : leak ? "hit" : stun ? "unknown":"local_only",
        contribution:rtc && leak ? 10 : 0};
    });
    return {mode:stun?"stun":"local",status:"ok",generation,checked_at:now(),temporary_session:true,
      detected_tz:timezone,expected_tz:timezone,tz_matches_expected:true,webrtc,signals,score:leak?10:null,
      coverage:{total:10,measured:leak?10:9,complete:leak,note:leak?"complete":stun?"UDP 隔离时 WebRTC 不计分":"webrtc_local_only"},
      env_checks:{webdriver:"clear","headless-ua":"clear","chrome-object":"na","notification-permission":"clear"},
      device:{platform:"Linux aarch64",screen:"1440x900",dpr:1,renderer_class:"software",webgl_renderer:"llvmpipe"}};
  }
  const reply = data => structuredClone(data);
  function outside() {
    throw new Error("此操作不在" + (host ? "主机" : " VM ") + "模拟演练范围内。");
  }
  function denied() {
    throw new Error("请先完成模拟部署并确认虚拟机正在运行。");
  }
  function example(node, link) {
    return node && Object.keys(node).length===3 && [node.type,node.server,node.port].every(
      value => typeof value==="string" || typeof value==="number") &&
      node.type+"://"+node.server+":"+node.port===link;
  }
  const listener = {value:"demo-in",label:"东京 · 示例专用代理 · 42123"};
  let sample, plan, job;
  function hostStatus() {
    if (!job) return {state:"idle"};
    const {action,started,labels} = job;
    const current = Math.floor((Date.now()-started)/1200);
    const steps = labels.map((label,i)=>({id:String(i),label,
      state:i<current ? "complete" : i===current ? "running" : "pending"}));
    if (current<steps.length) return {state:"running",steps,name:env};
    if (action==="install") {
      dependencies=false;
      job=undefined;
      return {state:"idle"};
    }
    if (action==="listener") return {state:"action_required",name:env,reload_required:true,
      message:"示例连接已添加。下一步将模拟重载并复检，无需操作 Clash Verge。"};
    return {state:"complete",name:env,steps,step:"主机模拟部署完成",
      message:env+" · 示例出口 "+measured.egress_ip+" · "+meta.city+" · "+timezone};
  }
  function hostRoute(path, body) {
    const only = (...keys)=>Object.keys(body).every(k=>keys.includes(k));
    function preview(action, data) {
      plan = {action,ticket:"host-plan-"+(++hostSequence),maintenance:action==="listener",...data};
      return reply(plan);
    }
    if (path==="/api/local/status" && only()) return hostStatus();
    if (path==="/api/local/list" && only()) return {hosts:[]};
    if (path==="/api/local/cancel" && only("ticket") && plan && body.ticket===plan.ticket) {
      plan=undefined;
      return {};
    }
    const state = hostStatus().state;
    if (state==="running" || state==="complete") return outside();
    if (path==="/api/local/run") {
      if (!plan || !only("ticket","maintenance","package","confirm_exit") || body.ticket!==plan.ticket ||
          body.maintenance!==plan.maintenance || body.package!==plan.package ||
          body.confirm_exit!==(plan.external ? measured.egress_ip : undefined)) return outside();
      const {action} = plan;
      const labels = action==="install" ? ["模拟下载应用","模拟安装并复查"] :
        action==="listener" ? ["模拟备份配置","添加示例双跳连接"] :
        [plan.external ? "复核专用代理" : "模拟重载并复检双跳","核对示例出口","生成示例入口"];
      job={action,started:Date.now(),labels};
      plan=undefined;
      return {};
    }
    if (state==="idle" && path==="/api/local/access" && only()) {
      sample=undefined;
      return reply({dependencies,notice:"",rules:[],ruleOrder:false,listeners:[listener]});
    }
    if (dependencies) {
      if (path!=="/api/local/preview" || !only("dependencies") || body.dependencies!==true) return outside();
      return preview("install",{package:"Clash Verge",missing:[{source:"示例安装包",destination:"模拟应用目录"}]});
    }
    if (state==="idle" && path==="/api/local/options" && only("automatic") && body.automatic===true)
      return reply({subscriptions:[verge]});
    if (state==="idle" && path==="/api/local/connect" && only("name","listener","confirmed") &&
        body.name===env && body.listener===listener.value && body.confirmed===true)
      return preview("publish",{...measured,external:true});
    const prepare = path==="/api/local/prepare";
    if (!prepare && path!=="/api/local/measure") return outside();
    const vps = Object.hasOwn(body,"first_hop");
    const node = vps ? example(body.first_hop,firstExample) && firstExample :
      body.subscription===verge.id && verge.nodes.find(n=>n===body.node);
    const resume = state==="action_required";
    if (!only("env","mounts","landing","resume",...(vps ? ["first_hop"] : ["subscription","node"]),
          ...(prepare ? ["seen_exit","manual_help"] : [])) ||
        body.env!==env || !Array.isArray(body.mounts) || body.mounts.length || body.manual_help!==undefined ||
        body.resume!==resume || !node || !example(body.landing,landingExample)) return outside();
    if (!prepare) {
      if (resume) return outside();
      sample={node,proof:"host-sample-"+(++hostSequence)};
      return reply({...measured,proof:sample.proof});
    }
    const seen=body.seen_exit;
    if (sample?.node!==node || !seen || Object.keys(seen).length!==3 || seen.proof!==sample.proof ||
        seen.egress_ip!==measured.egress_ip || seen.timezone!==timezone) return outside();
    return preview(resume ? "publish" : "listener",measured);
  }
  function route(path, body) {
    if (!body || typeof body!=="object" || Array.isArray(body)) return outside();
    if (host) return hostRoute(path, body);
    switch (path) {
      case "/api/clients": return reply({clients});
      case "/api/clients/nodes":
        if (Object.keys(body).length!==1 || !Object.hasOwn(nodes,body.client)) return outside();
        return reply({nodes:nodes[body.client]});
      case "/api/catalog": return reply({subscriptions:[verge]});
      case "/api/instances": return reply({instances:started===null ? [] : [progress()]});
      case "/api/preview/cancel": planned=null; return {};
      case "/api/run":
        if (body.ticket!=="demo-plan" || !planned || (done() && body.maintenance!==true)) return denied();
        chosen=planned; planned=null; started=Date.now(); running=true; generation++;
        operation=null; last=null; stamp=undefined; fault="";
        return {env};
      case "/api/terminal":
        if (body.kind!=="vm" || body.name!==env || body.confirmed!==true) return outside();
        return done() && !unavailable() ? {opened:true,preview:true} : denied();
    }
    if (body.env!==env) return outside();
    if (path==="/api/status") return progress();
    if (path==="/api/measure" || path==="/api/prepare") {
      const name = example(body.first_hop,firstExample) ? "模拟首跳 VPS" :
        body.subscription===verge.id ? verge.nodes.find(n=>n===body.node) :
        Object.hasOwn(nodes,body.client) && nodes[body.client].find(n=>n.value===body.node)?.label;
      if (!name || !example(body.landing,landingExample)) throw new Error("请选择虚构节点并填入演练示例。");
      if (path==="/api/measure") return reply(measured);
      if (body.seen_exit?.proof!==measured.proof || !!body.rebind!==done()) return outside();
      planned=name;
      return reply({...measured,ticket:"demo-plan",summary:"模拟实例 "+env+"，首跳 "+name+"，出口位于东京。",
        mounts:[],host_port:7890,ports:{SSH_LOCAL_PORT:22022,BROWSER_VNC_PORT:15900},
        host_maintenance:false,vm_maintenance:done(),requires_maintenance:done()});
    }
    if (!done()) return outside();
    switch (path) {
      case "/api/panel/status": return reply(status());
      case "/api/panel/operation": return reply(lifecycle());
      case "/api/panel/summary": return reply({...lifecycle(),vm:running?"Running":"Stopped",...verification()});
      case "/api/panel/vm/start":
      case "/api/panel/vm/stop":
        generation++; stamp=undefined;
        operation={action:path.endsWith("/stop")?"vm_stop":"vm_start",state:"running",started_at:now()};
        return reply(lifecycle());
      case "/api/panel/egress/auto/on":
      case "/api/panel/egress/auto/off": auto=path.endsWith("/on"); return reply({auto_egress:auto});
      case "/api/ready":
        stamp=unavailable()?undefined:now();
        return reply({...verification(),checked_at:stamp || now()});
      case "/api/panel/egress":
      case "/api/panel/egress/auto": return running ? reply(exit()) : denied();
      case "/api/panel/firefox-audit":
      case "/api/panel/firefox-audit-stun": return unavailable() ? denied() : reply(firefox(path.endsWith("-stun")));
      default: return outside();
    }
  }
  function wait(ms,session,request) {
    return new Promise((resolve,reject) => {
      function finish() {
        clearTimeout(timer);
        session.removeEventListener("abort",finish);
        request?.removeEventListener("abort",finish);
        if (session.aborted || request?.aborted) reject(new DOMException("Aborted","AbortError"));
        else resolve();
      }
      const timer = setTimeout(finish, ms);
      session.addEventListener("abort",finish);
      request?.addEventListener("abort",finish);
    });
  }
  return {
    host,
    done,
    get fault() {return fault;},
    setFault(next) {
      lifetime.abort();
      lifetime = new AbortController();
      fault=next; generation++; stamp=undefined; last=null;
    },
    dispose() {lifetime.abort();},
    async post(path,body,requestSignal) {
      const session=lifetime.signal;
      session.throwIfAborted();
      requestSignal?.throwIfAborted();
      if (host ? ["/api/local/connect","/api/local/measure","/api/local/prepare"].includes(path)
               : path==="/api/measure" || path==="/api/prepare") await wait(650,session,requestSignal);
      if (!host && ["/api/ready","/api/panel/egress","/api/panel/egress/auto","/api/panel/firefox-audit",
           "/api/panel/firefox-audit-stun"].includes(path)) await wait(1500,session,requestSignal);
      session.throwIfAborted();
      requestSignal?.throwIfAborted();
      return route(path,body);
    }
  };
}
