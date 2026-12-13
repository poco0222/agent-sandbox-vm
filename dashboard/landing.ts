// Only translate a single node. Never open the supplied URL or fetch a subscription.
type Node = {type:string; server:string; port:number; [option:string]:unknown};
function base64(text:string) {
  const bytes = atob(text.replaceAll("-", "+").replaceAll("_", "/"));
  return new TextDecoder("utf-8", {fatal:true}).decode(Uint8Array.from(bytes, c=>c.charCodeAt(0)));
}

function transport(node:Node, query:URLSearchParams) {
  function take(key:string) {
    const values = query.getAll(key);
    if (values.length > 1) throw new Error();
    query.delete(key);
    return values[0] ?? "";
  }
  const network = take("type") || "tcp";
  const security = take("security") || (node.type==="trojan" ? "tls" : "none");
  if (!["none","tls","reality"].includes(security) || (node.type==="trojan" && security==="none")) throw new Error();
  if (security !== "none") {
    node.tls = true;
    const sni = take("sni"), fp = take("fp"), alpn = take("alpn");
    if (sni) node[node.type==="trojan" ? "sni" : "servername"] = sni;
    if (fp) node["client-fingerprint"] = fp;
    if (alpn) node.alpn = alpn.split(",");
    if (security==="reality") {
      const key = take("pbk");
      if (!key || node.type==="vmess") throw new Error();
      node["reality-opts"] = {"public-key":key,"short-id":take("sid")};
    }
  }
  if (network==="ws") {
    const host = take("host");
    node.network = "ws";
    node["ws-opts"] = {path:take("path") || "/", ...(host && {headers:{Host:host}})};
  } else if (network==="grpc") {
    node.network = "grpc";
    node["grpc-opts"] = {"grpc-service-name":take("serviceName")};
  } else if (network!=="tcp" || !["","none"].includes(take("headerType"))) throw new Error();
  if (node.type==="vless") {
    const flow = take("flow");
    const path = take("spx");
    if (path && (security!=="reality" || path!=="/")) throw new Error();
    if (flow) node.flow = flow;
    if (!["","none"].includes(take("encryption"))) throw new Error();
  }
  if (query.toString()) throw new Error();
  return node;
}

function wireguard(text:string):Node {
  const values = new Map<string,string>();
  let section = "";
  for (const line of text.split(/\r?\n/)) {
    const part = line.split("#")[0].trim();
    if (!part) continue;
    if (part==="[Interface]" && !section) { section="interface"; continue; }
    if (part==="[Peer]" && section==="interface") { section="peer"; continue; }
    const pair = /^([a-z]+)\s*=\s*(.+)$/i.exec(part);
    if (!pair || values.has(pair[1]) || !(section==="interface" ? ["Address","PrivateKey","DNS","MTU"] :
      section==="peer" ? ["PublicKey","PresharedKey","AllowedIPs","Endpoint","PersistentKeepalive"] : []).includes(pair[1])) throw new Error();
    values.set(pair[1],pair[2]);
  }
  const [server,port,...rest] = (values.get("Endpoint") || "").split(":");
  const addresses = values.get("Address")?.split(",").map(x=>x.trim().split("/")[0]);
  const ip = addresses?.find(x=>!x.includes(":"));
  if (rest.length || !ip || !values.get("PrivateKey") || !values.get("PublicKey") ||
      !values.get("AllowedIPs")?.split(",").some(x=>x.trim()==="0.0.0.0/0")) throw new Error();
  const node:Node = {type:"wireguard",server,port:Number(port),ip,"private-key":values.get("PrivateKey"),"public-key":values.get("PublicKey")};
  if (values.has("PresharedKey")) node["pre-shared-key"]=values.get("PresharedKey");
  if (values.has("MTU")) node.mtu=Number(values.get("MTU"));
  if (values.has("PersistentKeepalive")) node["persistent-keepalive"]=Number(values.get("PersistentKeepalive"));
  return node;
}

function fromLink(text:string):Node {
  if (text.startsWith("[Interface]")) return wireguard(text);
  if (/[\r\n]/.test(text)) throw new Error();
  const plain = /^([a-zA-Z0-9.-]+):(\d+)(?::([^:]+):(.+))?$/.exec(text);
  if (plain) return {type:"socks5",server:plain[1],port:Number(plain[2]),
    ...(plain[3] && {username:plain[3],password:plain[4]})};
  if (!text.includes("://") && text.includes("@")) text = "socks5://"+text;
  const link = /^([a-z0-9]+):\/\/([^?#\s]+)(?:\?([^#]*))?(?:#.*)?$/i.exec(text);
  if (!link) throw new Error();
  let [, scheme, address, options] = link;
  scheme = scheme.toLowerCase();
  if (scheme==="hy2") scheme="hysteria2";
  if (scheme==="wg") scheme="wireguard";
  if (scheme==="mixed") scheme="socks5";
  if (scheme==="vmess") {
    if (options) throw new Error();
    const data = JSON.parse(base64(address));
    const {v,ps,add,port,id,aid,scy,net,type,tls,sni,host,path,alpn,fp,...extra} = data;
    if (typeof id!=="string" || !id || typeof add!=="string" || !/^\d+$/.test(String(port)) ||
        !/^\d+$/.test(String(aid ?? 0)) || Object.keys(extra).length || (type && type!=="none")) throw new Error();
    const query = new URLSearchParams({type:net || "tcp",security:tls || "none"});
    if (sni) query.set("sni",sni);
    if (fp) query.set("fp",fp);
    if (alpn) query.set("alpn",alpn);
    if (host) query.set("host",host);
    if (path) query.set(net==="grpc" ? "serviceName" : "path",path);
    return transport({type:"vmess",server:add,port:Number(port),uuid:id,alterId:Number(aid || 0),cipher:scy || "auto"},query);
  }
  const legacySS = scheme==="ss" && !address.includes("@");
  const encodedSocks = ["socks","socks5"].includes(scheme) && !address.includes("@") && !address.includes(":");
  if (legacySS || encodedSocks) address = base64(decodeURIComponent(address));
  const match = /^(?:(.+)@)?([a-zA-Z0-9.-]+):(\d{1,5})\/?$/.exec(address);
  if (!match) throw new Error();
  const node:Node = {type:scheme,server:match[2],port:Number(match[3])};
  const rawAuth = match[1] || "";
  if (!legacySS && !["ss","socks","socks5","wireguard"].includes(scheme) && rawAuth.includes("/")) throw new Error();
  let auth = legacySS || encodedSocks ? rawAuth : decodeURIComponent(rawAuth);
  if (scheme==="hysteria2" || scheme==="wireguard") {
    if (!auth) throw new Error();
    const q = new URLSearchParams(scheme==="wireguard" ? options?.replaceAll("+","%2B") : options);
    const keys:Record<string,string> = scheme==="hysteria2"
      ? {sni:"sni",obfs:"obfs","obfs-password":"obfs-password",alpn:"alpn"}
      : {publickey:"public-key",presharedkey:"pre-shared-key",
        address:"ip",ip:"ip",mtu:"mtu",reserved:"reserved"};
    if (scheme==="hysteria2") node.password=auth;
    else node["private-key"]=auth;
    for (const [key,value] of q) {
      if (scheme==="hysteria2" && key==="insecure" && ["0","false"].includes(value)) continue;
      const field=keys[key.toLowerCase().replaceAll("-","")] ?? keys[key.toLowerCase()];
      if (!field || field in node || !value) throw new Error();
      node[field] = field==="mtu" ? Number(value) : field==="ip" ? value.split(",")[0].split("/")[0] :
        field==="reserved" ? value.split(",").map(Number) : field==="alpn" ? value.split(",") : value;
    }
    if (scheme==="wireguard" && (!node.ip || !node["public-key"])) throw new Error();
    return node;
  }
  if (scheme==="trojan" || scheme==="vless") {
    if (!auth || (scheme==="vless" && auth.includes(":"))) throw new Error();
    node[scheme==="trojan" ? "password" : "uuid"] = auth;
    return transport(node,new URLSearchParams(options));
  }
  if (options || !["ss","socks","socks5","http","https"].includes(scheme)) throw new Error();
  if (scheme==="https") Object.assign(node,{type:"http",tls:true});
  if (scheme==="socks") node.type="socks5";
  if (auth && !auth.includes(":") && ["ss","socks5"].includes(node.type)) auth = base64(auth);
  if (auth || scheme==="ss") {
    const colon = auth.indexOf(":");
    if (colon<1 || colon===auth.length-1) throw new Error();
    node[scheme==="ss" ? "cipher" : "username"] = auth.slice(0,colon);
    node.password = auth.slice(colon+1);
  }
  return node;
}

// A masked single-line input encodes WireGuard line breaks. Files keep their original text.
export function parseLandingInput(raw:string):Node {
  const text = raw.trim();
  return parseLanding(text.startsWith("[Interface]") ? text.replaceAll("\\n","\n") : text);
}

export function parseLanding(raw:string):Node {
  const text = raw.trim();
  if (!text || new TextEncoder().encode(text).length>49152) throw new Error("请粘贴一条不超过 48 KB 的节点链接。");
  try {
    const node = fromLink(text);
    const labels = node.server.split(".");
    const valid = /^[0-9.]+$/.test(node.server)
      ? labels.length===4 && labels.every(part=>/^(0|[1-9]\d{0,2})$/.test(part) && Number(part)<=255)
      : labels.length>1 && node.server.length<=253 && /^[a-z]/i.test(labels.at(-1)!) &&
        labels.every(part=>/^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?$/i.test(part));
    if (!valid || !Number.isInteger(node.port) || node.port<1 || node.port>65535) throw new Error();
    return node;
  } catch {
    throw new Error("未能识别单个节点或存在不支持的参数。请检查分享链接，或导入单节点文件。");
  }
}
