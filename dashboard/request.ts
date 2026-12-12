export async function deploymentRequest(fields: FormData) {
  const value = (name: string) => String(fields.get(name) ?? "").trim();
  const body: Record<string, unknown> = {
    env: value("env"), subscription: fields.get("subscription"), node: fields.get("node"),
    egress_ip: value("egress-ip"), timezone: value("timezone"),
    agentspeed: fields.has("agentspeed"),
    mounts: value("mounts").split("\n").map(line => line.trim()).filter(Boolean),
  };
  if (value("source-file")) body.subscription_file = value("source-file");
  if (value("assets")) {
    try { body.assets = JSON.parse(value("assets")); }
    catch { throw new Error("离线材料应填写有效的 JSON 对象。"); }
  }
  const file = fields.get("landing-file");
  if (file instanceof File) {
    if (!file.size || file.size > 48 * 1024) throw new Error("请选择不超过 48 KB 的单节点配置文件。");
    try { body.landing_import = await file.text(); }
    catch { throw new Error("无法读取选中的单节点配置文件。"); }
  } else {
    const type = value("protocol");
    const landing: Record<string, unknown> = {type, server:value("server"), port:Number(value("port"))};
    for (const key of ["username","password","uuid","cipher"]) {
      if (fields.get(key)) landing[key] = fields.get(key);
    }
    if (type !== "ss" && type !== "trojan") landing.tls = fields.has("tls");
    if (value("sni")) landing[["vmess","vless"].includes(type) ? "servername" : "sni"] = value("sni");
    if (type === "vmess") Object.assign(landing, {alterId:0, cipher:"auto"});
    body.landing = landing;
  }
  return body;
}
