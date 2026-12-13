import { summaryPairing, api, forgetToken, instances, mode, panelRequest, writeToken } from "./api.ts";

const badgeText = {
  pass: "通过", fail: "未通过", unknown: "未知", not_run: "未检测",
  info: "状态", stopped: "已停止", warn: "待重测"
};
const text = {
  isolation_unverified: "网络隔离未通过或无法确认，已暂停自动出口检测和 Firefox 公网探测。请核对隔离规则后重测。",
  Running: "运行中", Stopped: "已停止", Broken: "异常", running: "运行中", unloaded: "未加载", "not running": "未运行",
  unpaired: "未配对", unavailable: "数据不可用", reachable: "端口可达", unreachable: "端口不可达",
  listening: "正在监听", not_listening: "未监听", active: "运行中", inactive: "未启动",
  failed: "服务失败", activating: "启动中", deactivating: "停止中", reloading: "重新加载中",
  disabled: "已关闭", masked: "已屏蔽", static: "静态", loaded: "已加载", "not-found": "未安装", not_found: "未安装",
  unexpected: "设置与预期不符", missing: "配置项缺失", not_run: "未检测",
  confined: "已限制仅走本地隧道 DNS", unconfined: "存在非本地 DNS 配置", resolved_active: "systemd-resolved 仍在运行",
  zh_locale: "检测到中文 Locale", not_utf8: "非 UTF-8 编码",
  not_generated: "en_US.UTF-8 未生成", not_loadable: "Locale 无法加载",
  anthropic_base_url_set: "已设置 ANTHROPIC_BASE_URL", proxy_env_present: "检测到代理环境变量",
  hardened: "持久化与启动顺序已加固", unhardened: "启动依赖加固缺失",
  clean: "无污染环境变量", enabled: "存在未隔离 IPv6",
  verified: "内核规则与配置一致", differs: "内核规则与配置不一致",
  missing_rules: "内核缺少所需规则", missing_or_unavailable: "无法读取内核规则",
  rules_only_no_fault_drill: "规则已核对（未做断代理演练）",
  matched: "命中目标规则", no_match: "未命中目标规则", invalid_rules: "无法确认规则顺序",
  preempted: "目标规则被更早的规则覆盖", invalid_route: "代理组或节点异常",
  wrong_mode: "Clash 未处于规则模式", no_socket: "找不到 Clash 控制接口",
  controller_unavailable: "Clash 控制接口不可用", vm_not_running: "VM 已停止或无法确认正在运行",
  browser_not_running: "客机 Firefox 会话未启动", session_changed: "检测期间客机 Firefox 会话已切换或关闭",
  browser_open_failed: "无法在客机 Firefox 中打开检测标签页",
  browser_session_failed: "Firefox 检测会话未能正常启动或结束",
  browser_egress_failed: "启动前的公网出口校验未通过，未启动 Firefox",
  invalid_report: "客机诊断页回传的报告无效", audit_failed: "客机 Firefox 环境采样失败",
  mismatch: "与预期 IP 或时区不一致", dns_failed: "DNS 解析失败", connect_failed: "连接失败",
  http_error: "检测服务返回 HTTP 错误", timeout: "检测超时", ssh_failed: "无法连接客机",
  probe_failed: "客机检测失败", invalid_response: "检测服务返回的数据不完整",
  guest_timeout: "客机检测命令未及时返回", guest_probe_failed: "备用检测未完成",
  http_response: "HTTPS 可达", preference_failed: "自动检测设置保存失败",
  collector_unavailable: "无法获取状态，请确认诊断进程和实例配置", busy: "已有检测正在进行，请稍候",
  read_only: "当前面板为只读模式，不允许启停 VM",
  write_forbidden: "控制凭证无效或已过期，请从启动面板时打开的链接重新进入",
  forbidden: "请求未通过安全校验",
  invalid_request: "请求格式无效",
  operation_in_progress: "已有 VM 启停操作正在进行",
  lock_unavailable: "无法获取 VM 生命周期锁",
  start_timeout: "启动超时：等待 VM SSH 就绪超时",
  tunnel_timeout: "隧道超时：反向隧道未在预期时间内就绪",
  start_failed: "启动失败：VM 或启动脚本返回错误",
  stop_failed: "停止失败：切断隧道或停止 VM 过程中出错",
  op_poll_lost: "操作进度轮询中断，请点击「刷新状态」确认实际状态",
  reputation_unconfigured: "未评估（未配置信誉源）",
  missing_egress_ip: "本次未取得出口 IP",
  reputation_no_ip: "原站未识别出口 IP",
  reputation_ip_mismatch: "原站所见 IP 与本次出口不一致",
  reputation_rate_limited: "原站查询限流，请稍后重试",
  upstream_unconfigured: "原站未配置信誉源",
  reputation_degraded: "原站信誉源暂不可用",
  reputation_no_score: "原站数据不足，暂无评分",
  webrtc_local_only: "仅本地模式未测公网 STUN",
  webrtc_stun_timeout: "WebRTC STUN 超时，无法确认",
  webrtc_stun_error: "WebRTC STUN 探测出错，无法确认",
  stun_timeout: "WebRTC STUN 超时，无法确认",
  stun_timeout_with_local_ip: "发现 IP 候选，STUN 未完成",
  complete_udp_blocked: "旧版样本无法确认 UDP 阻断，请重测",
  browser_script_unavailable: "无法读取浏览器脚本时区（证据不完整）",
  stale_due_to_lifecycle: "采样期间 VM 状态已变化，结果已丢弃",
  stale_snapshot: "状态采样期间发生 VM 启停，尚未取得最新状态，请点击「刷新状态」",
  partial: "部分项目未能采样",
  incomplete: "部分项目未能采样",
  incomplete_signals: "部分项目未能采样",
  shutting_down: "面板正在关闭",
  no_mounts: "未配置共享挂载",
  extra_mount: "存在未配置挂载",
  missing_mount: "存在缺失挂载",
  unobserved: "未观测",
  "virtual-gpu": "虚拟 GPU",
  "driver-reported": "驱动报告的渲染器",
  software: "软件渲染",
  llvmpipe: "软件渲染 (llvmpipe)",
  swiftshader: "软件渲染 (SwiftShader)",
  hardware: "硬件加速"
};
const labels = {
  vm: ["Lima 虚拟机", "Lima", "VM 处于 Running"],
  vm_agent: ["VM LaunchAgent", "macOS launchd", "VM 管理进程运行"],
  orca: ["Orca 配对", "Orca 本机运行态", "ready / connected"],
  "orca-serve.service": ["客机 Orca 服务", "客机 systemd", "服务运行"],
  orca_usage: ["Orca OAuth 用量查询", "客机 Orca 设置", "关闭"],
  browser: ["Firefox 会话", "客机会话状态", "按需启动（系统观察）"],
  host_proxy: ["宿主 Clash 端口", "宿主机回环端口", "端口可达"],
  tunnel_agent: ["反向隧道进程", "macOS launchd", "隧道管理进程运行"],
  tunnel_listener: ["客机隧道端口", "客机回环端口", "端口正在监听"],
  firewall: ["nftables 内核规则", "客机内核与 /etc/nftables.conf", "所需规则存在且与配置一致"],
  "nftables.service": ["nftables 服务", "客机 systemd", "服务运行"],
  "systemd-networkd.service": ["客机网络服务", "客机 systemd", "服务运行"],
  "mihomo.service": ["客机 Mihomo", "客机 systemd", "服务运行"],
  clash_rules: ["Clash 首跳规则", "宿主 Clash 运行态", "规则模式，目标出口命中专用规则"],
  clash_connections: ["Clash 活跃链路", "宿主 Clash 已建立的 VDS 连接", "实际链路走预期代理组"],
  guest_tz: ["客机时区对齐", "客机系统 /etc/localtime 与会话脚本", "系统、reviewer 与浏览器脚本时区及 UTC 偏移一致"],
  guest_locale: ["客机 Locale", "客机 /etc/default/locale 与 locale -a", "en_US.UTF-8 已生成且可加载"],
  dns_isolation: ["DNS 隔离", "客机 /etc/resolv.conf 与 systemd-resolved", "仅走内部隧道 DNS，不直接请求公网 DNS"],
  ipv6_isolation: ["IPv6 隔离", "客机 sysctl 与路由表", "已禁用 IPv6 且无全局地址或默认路由"],
  systemd_hardening: ["systemd 启动顺序加固", "客机 systemd drop-in", "nftables 持久化且 networkd 依赖 nftables"],
  claude_env_hygiene: ["环境变量卫生", "客机默认 shell 与进程环境", "未设置 ANTHROPIC_BASE_URL 与代理环境变量"],
  mount_boundary: ["共享目录挂载边界", "Lima 配置与客机 virtiofs 挂载", "挂载集合与只读边界完全一致"],
  guest_fonts: ["客机字体观察", "客机 fc-list 字体枚举", "系统级观察，不参与隔离通过判定"]
};
const signalLabels = {
  timezone: "系统时区",
  tz: "系统时区",
  "system-timezone": "系统时区",
  system_timezone: "系统时区",
  "timezone-offset": "UTC 时区偏移",
  timezone_offset: "UTC 时区偏移",
  timezoneOffset: "UTC 时区偏移",
  offset: "UTC 时区偏移",
  language: "浏览器语言",
  languages: "浏览器语言列表",
  intl: "Intl 区域格式化",
  "intl-locale": "Intl 区域与日历",
  intl_locale: "Intl 区域与日历",
  intlLocale: "Intl 区域格式化",
  locale: "区域与格式",
  "date-format": "日期时间格式",
  date_format: "日期时间格式",
  "number-format": "数字与货币格式",
  number_format: "数字与货币格式",
  currency: "货币与区域格式",
  fonts: "中文字体指纹",
  "cn-fonts": "中文字体指纹",
  cn_fonts: "中文字体指纹",
  "cjk-fonts": "CJK 字体指纹",
  cjk_fonts: "CJK 字体指纹",
  "vendor-fonts": "国产厂商字体",
  vendor_fonts: "国产厂商字体",
  vendorFonts: "国产厂商字体",
  webrtc: "WebRTC IP / 候选地址",
  "webrtc-ip": "WebRTC IP / 候选地址",
  webrtc_ip: "WebRTC IP / 候选地址",
  "webrtc-leak": "WebRTC 泄漏探测",
  webrtc_leak: "WebRTC 泄漏探测",
  webrtcLeak: "WebRTC 泄漏探测",
  cnBrowser: "国产浏览器特征",
  deviceVendor: "国产设备厂商",
  speech: "语音合成声音列表",
  voices: "语音合成声音列表",
  "speech-voices": "语音合成声音列表",
  speech_voices: "语音合成声音列表",
  canvas: "Canvas / Emoji 渲染",
  emoji: "Emoji 渲染特征",
  webgl: "WebGL 图形渲染特征",
  audio: "AudioContext 音频指纹",
  screen: "屏幕与分辨率特征",
  connection: "网络下行连接特征",
  "client-hints": "User-Agent 客户端提示",
  client_hints: "User-Agent 客户端提示"
};
const envCheckMeta = [
  ["webdriver", "WebDriver 标记"],
  ["headless-ua", "无头浏览器标记"],
  ["chrome-object", "window.chrome 对象"],
  ["notification-permission", "通知权限一致性"]
];
const runtimeIds = ["vm", "vm_agent", "orca", "orca-serve.service", "orca_usage", "browser"];
const networkIds = [
  "host_proxy", "tunnel_agent", "tunnel_listener", "firewall",
  "nftables.service", "systemd-networkd.service", "mihomo.service",
  "clash_rules", "clash_connections"
];
const guestIds = [
  "guest_tz", "guest_locale", "dns_isolation", "ipv6_isolation",
  "systemd_hardening", "claude_env_hygiene", "mount_boundary", "guest_fonts"
];
const allCheckIds = [...runtimeIds, ...networkIds, ...guestIds];
const isolationIds = [
  ...networkIds,
  "guest_tz", "guest_locale", "dns_isolation", "ipv6_isolation",
  "systemd_hardening", "claude_env_hygiene", "mount_boundary"
];
const gatedRuntimeIds = ["vm", "vm_agent", "orca", "orca-serve.service", "orca_usage"];
const gatedGuestIds = [
  "guest_tz", "guest_locale", "dns_isolation", "ipv6_isolation",
  "systemd_hardening", "claude_env_hygiene", "mount_boundary"
];

function label(value) {
  if (value === undefined || value === null || value === "") return "—";
  return Object.hasOwn(text, value) ? text[value] : String(value);
}
function time(value) {
  if (!value) return "—";
  const parsed = new Date(value);
  return Number.isNaN(parsed.getTime()) ? String(value) : parsed.toLocaleString("zh-CN", {hour12: false});
}
function safeStr(value) {
  if (value === undefined || value === null || value === "") return "";
  return String(value);
}
function formatListOrStr(value, emptyLabel) {
  if (value === undefined || value === null) return "";
  if (Array.isArray(value)) {
    return value.length ? value.map(item => String(item)).join("，") : emptyLabel;
  }
  const str = String(value).trim();
  if (!str) return emptyLabel;
  return label(str);
}
function formatBoolFlag(value, trueText, falseText) {
  if (typeof value === "boolean") return value ? trueText : falseText;
  if (value === undefined || value === null || value === "") return "";
  return label(String(value));
}
function formatCountOrList(value, unit) {
  if (value === undefined || value === null) return "";
  if (typeof value === "number") return value + " " + unit;
  if (Array.isArray(value)) {
    return value.length ? value.length + " " + unit + "（" + value.join("，") + "）" : "0 " + unit;
  }
  return String(value);
}
function countHits(value) {
  if (typeof value === "number") return value;
  if (Array.isArray(value)) return value.length;
  return 0;
}
function formatFontHits(value) {
  if (value === undefined || value === null) return "";
  if (typeof value === "number") return value > 0 ? "命中 " + value + " 项" : "未命中（0 项）";
  if (Array.isArray(value)) return value.length ? "命中 " + value.length + " 项（" + value.join("，") + "）" : "未命中（0 项）";
  if (typeof value === "boolean") return value ? "命中" : "未命中";
  return label(String(value));
}
function formatMountField(value) {
  if (value === undefined || value === null) return "";
  if (Array.isArray(value)) return value.length ? value.join("；") : "无";
  if (typeof value === "number") return value > 0 ? value + " 处" : "无";
  if (typeof value === "boolean") return value ? "存在异常" : "无";
  const str = String(value).trim();
  return str ? str : "无";
}
function formatMissingExtra(missing, extra) {
  const hasMissing = missing !== undefined && missing !== null;
  const hasExtra = extra !== undefined && extra !== null;
  if (!hasMissing && !hasExtra) return "";
  const parts = [];
  if (Array.isArray(missing) && missing.length) parts.push("缺失：" + missing.join("，"));
  else if (typeof missing === "number" && missing > 0) parts.push("缺失 " + missing + " 项");
  else if (typeof missing === "string" && missing.trim()) parts.push("缺失：" + missing.trim());
  if (Array.isArray(extra) && extra.length) parts.push("额外：" + extra.join("，"));
  else if (typeof extra === "number" && extra > 0) parts.push("额外 " + extra + " 项");
  else if (typeof extra === "string" && extra.trim()) parts.push("额外：" + extra.trim());
  return parts.length ? parts.join("；") : "无";
}
function formatVarNamesOnly(value) {
  if (value === undefined || value === null) return "";
  if (Array.isArray(value)) {
    const names = value.map(item => String(item).split("=")[0].trim()).filter(Boolean);
    return names.length ? names.join("，") : "未设置";
  }
  if (typeof value === "boolean") return value ? "存在代理变量" : "未设置";
  const raw = String(value).trim();
  if (!raw || raw === "none" || raw === "false") return "未设置";
  const names = raw.split(/[,\s]+/).map(item => item.split("=")[0].trim()).filter(Boolean);
  return names.length ? names.join("，") : "未设置";
}
function formatTzSystem(sysTz, target) {
  if (!sysTz && !target) return "";
  if (sysTz && target) return sysTz + "（" + target + "）";
  return String(sysTz || target);
}
function formatSlashState(value) {
  if (value === undefined || value === null || value === "") return "";
  const str = String(value);
  if (!str.includes("/")) return label(str);
  return str.split("/").map(part => label(part.trim())).join(" / ");
}
function formatOffsetCompare(check) {
  const parts = [];
  if (check.expected_offset !== undefined && check.expected_offset !== null && check.expected_offset !== "") {
    parts.push("预期 " + check.expected_offset);
  }
  if (check.system_offset !== undefined && check.system_offset !== null && check.system_offset !== "") {
    parts.push("系统 " + check.system_offset);
  }
  if (check.reviewer_offset !== undefined && check.reviewer_offset !== null && check.reviewer_offset !== "") {
    parts.push("reviewer " + check.reviewer_offset);
  }
  return parts.join(" · ");
}
function isIssueStatus(status) {
  return status === "fail" || status === "warn" || status === "unknown";
}

function checkValueText(id, check) {
  const raw = check.value;
  if (raw === undefined || raw === null || raw === "") {
    if (check.status === "not_run") return "未检测";
    if (check.status === "unknown") return "数据不可用";
    return "—";
  }
  if (id === "guest_tz") {
    if (raw === "matched" || raw === "aligned" || raw === "consistent" || raw === "ok") return "时区与偏移一致";
    if (raw === "browser_script_unavailable") return "无法读取浏览器脚本时区";
    if (raw === "mismatch" || raw === "tz_mismatch") return "时区与预期不一致";
    if (raw === "offset_mismatch") return "UTC 偏移与预期不一致";
  } else if (id === "guest_locale") {
    if (raw === "matched" || raw === "ok" || raw === "valid") return check.lang || "Locale 已就绪";
    if (raw === "unexpected") return "Locale 非 en_US.UTF-8";
    if (raw === "zh_locale") return "检测到中文 Locale";
    if (raw === "not_utf8") return "非 UTF-8 编码";
    if (raw === "not_generated") return "en_US.UTF-8 未生成";
    if (raw === "not_loadable") return "Locale 无法加载";
    if (raw === "mismatch") return "Locale 与预期不一致";
  } else if (id === "dns_isolation") {
    if (raw === "confined" || raw === "isolated" || raw === "ok" || raw === "matched" || raw === "clean") return "已限制仅走本地隧道 DNS";
    if (raw === "resolved_active") return "systemd-resolved 仍在运行";
    if (raw === "unconfined" || raw === "exposed" || raw === "leaked" || raw === "mismatch") return "存在 DNS 泄漏风险";
  } else if (id === "ipv6_isolation") {
    if (raw === "disabled" || raw === "isolated" || raw === "ok" || raw === "matched" || raw === "clean") return "IPv6 已禁用且无路由";
    if (raw === "enabled" || raw === "exposed" || raw === "leaked") return "存在未隔离 IPv6";
  } else if (id === "systemd_hardening") {
    if (raw === "hardened" || raw === "configured" || raw === "ok" || raw === "matched") return "持久化与启动顺序已加固";
    if (raw === "unhardened" || raw === "missing" || raw === "mismatch") return "启动依赖加固缺失";
  } else if (id === "claude_env_hygiene") {
    if (raw === "clean" || raw === "ok" || raw === "matched") return "无污染环境变量";
    if (raw === "anthropic_base_url_set") return "已设置 ANTHROPIC_BASE_URL";
    if (raw === "proxy_env_present") return "检测到代理环境变量";
    if (raw === "dirty" || raw === "exposed" || raw === "present") return "检测到代理或 Base URL 变量";
  } else if (id === "mount_boundary") {
    if (raw === "matched" || raw === "ok" || raw === "clean") return "挂载边界与配置一致";
    if (raw === "no_mounts") return "未配置共享挂载";
    if (raw === "extra_mount") return "存在未配置挂载";
    if (raw === "missing_mount") return "存在缺失挂载";
    if (raw === "mismatch" || raw === "unexpected_rw") return "挂载边界存在异常";
  } else if (id === "guest_fonts") {
    if (raw === "none") return "未命中常见中文字体";
    if (check.status === "info" || raw === "observed" || raw === "ok" || raw === "clean" || /^sc=\d+,tc=\d+,vendor=\d+$/.test(String(raw))) {
      const sc = countHits(check.sc_hits);
      const vendor = countHits(check.vendor_hits);
      const tc = countHits(check.tc_hits);
      const total = sc + vendor + tc;
      if (total > 0) return "命中 简中 " + sc + " · 厂商 " + vendor + " · 繁中 " + tc;
      return "未命中常见中文字体";
    }
  }
  return label(raw);
}

function buildCheckDetails(id, local) {
  const [name, source, expected] = labels[id];
  const check = local?.checks?.[id] || {status: "unknown"};
  let evidence = checkValueText(id, check);
  let glance = check.status === "not_run" ? "" : evidence;
  let extra = check.pid ? [["进程 PID", String(check.pid), "mono"]] : [];

  if (id === "browser" && check.invocation_id) {
    extra.push(["会话 Invocation", String(check.invocation_id), "mono"]);
  }
  if (id === "firewall") {
    const noteText = check.note ? label(check.note) : (check.status === "pass" ? "规则已核对（未做断代理演练）" : "");
    if (noteText) extra.push(["核查说明", noteText, ""]);
  }
  if (id === "clash_rules" && check.mode) {
    extra = [
      ["当前模式", check.mode, "mono"],
      ["规则位置", check.position ? String(check.position) : "", "mono"],
      ["规则解析链路", Array.isArray(check.route) ? check.route.join(" → ") : "", "mono span-all"]
    ];
  }
  if (id === "clash_connections" && typeof check.value === "number") {
    evidence = glance = check.status === "unknown" ? "活跃连接数据不完整" :
      check.value ? check.value + " 条连接" : "未观测到连接";
    const routes = Array.isArray(check.routes) ? check.routes : [];
    extra = [["已观测链路", routes.map(item => item.count + " 条 · " + item.route).join("；"), "mono span-all"]];
  }
  if (id === "guest_tz") {
    if (check.status === "pass" && check.system_tz) {
      glance = check.system_tz + (check.system_offset ? " (" + check.system_offset + ")" : "");
    }
    extra = [
      ["预期时区", safeStr(check.expected_tz), "mono"],
      ["UTC 偏移比对", formatOffsetCompare(check), "mono"],
      ["系统时区", formatTzSystem(check.system_tz, check.localtime_target), "mono span-all"],
      ["reviewer TZ", safeStr(check.reviewer_tz), "mono"],
      ["浏览器脚本 TZ", safeStr(check.browser_script_tz), "mono"]
    ];
  }
  if (id === "guest_locale") {
    if (check.status === "pass" && check.lang) glance = check.lang;
    extra = [
      ["LANG", safeStr(check.lang), "mono"],
      ["LC_ALL", safeStr(check.lc_all), "mono"],
      ["已生成 (locale -a)", formatBoolFlag(check.generated, "是", "否"), ""],
      ["可加载", formatBoolFlag(check.loadable, "是", "否"), ""]
    ];
  }
  if (id === "dns_isolation") {
    extra = [
      ["/etc/resolv.conf", formatListOrStr(check.nameservers, "无 nameserver"), "mono"],
      ["systemd-resolved", formatSlashState(check.resolved_state), ""]
    ];
  }
  if (id === "ipv6_isolation") {
    extra = [
      ["sysctl 禁用", formatBoolFlag(check.sysctl_disabled, "已全部禁用", "未完全禁用"), ""],
      ["全局 IPv6 地址", formatCountOrList(check.global_addrs, "个"), "mono"],
      ["IPv6 默认路由", formatCountOrList(check.default_routes, "条"), "mono"]
    ];
  }
  if (id === "systemd_hardening") {
    extra = [
      ["nftables 持久化", formatBoolFlag(check.nftables_persist, "已配置", "未配置"), ""],
      ["networkd 依赖 nftables", formatBoolFlag(check.networkd_requires_nftables, "已配置", "未配置"), ""]
    ];
  }
  if (id === "claude_env_hygiene") {
    extra = [
      ["ANTHROPIC_BASE_URL", formatBoolFlag(check.anthropic_base_url_present, "已设置", "未设置"), ""],
      ["代理环境变量", formatVarNamesOnly(check.proxy_vars_present), "mono"]
    ];
  }
  if (id === "mount_boundary") {
    if (check.status === "pass" && typeof check.mounted_count === "number") {
      glance = evidence + "（" + check.mounted_count + " 处）";
    }
    extra = [
      ["配置挂载数", check.configured_count !== undefined && check.configured_count !== null ? String(check.configured_count) : "", "mono"],
      ["客机 virtiofs 挂载", check.mounted_count !== undefined && check.mounted_count !== null ? String(check.mounted_count) : "", "mono"],
      ["异常可写挂载", formatMountField(check.unexpected_rw), "mono"],
      ["缺失/额外挂载", formatMissingExtra(check.missing, check.extra), "mono"]
    ];
  }
  if (id === "guest_fonts") {
    extra = [
      ["观察说明", check.status === "not_run" ? "" : "fc-list 系统级观察（不代替浏览器 Canvas 得分）", "span-all"],
      ["简体中文字体", formatFontHits(check.sc_hits), ""],
      ["国产厂商字体", formatFontHits(check.vendor_hits), ""],
      ["繁体字体", formatFontHits(check.tc_hits), ""]
    ];
  }
  if (check.status === "not_run" && local?.checks?.vm?.status === "stopped" && id !== "clash_connections") {
    evidence = "VM 已停止";
  }

  return {
    id,
    name,
    status: check.status || "unknown",
    badge: badgeText[check.status] || "未知",
    glance,
    rows: [
      ["实测状态", evidence, ""],
      ["预期基线", expected, ""],
      ...extra,
      ["检查来源", source, ""],
      ["采样时间", time(local?.checked_at), "mono"]
    ]
  };
}

function checkScopeText(id) {
  if (runtimeIds.includes(id)) {
    return "运行与连接 · " + (gatedRuntimeIds.includes(id) ? "必检项" : "观察项");
  }
  if (networkIds.includes(id)) {
    return "网络与隔离 · 必检项";
  }
  return "客机环境与边界 · " + (gatedGuestIds.includes(id) ? "必检项" : "观察项");
}

function routeContext(snapshot) {
  const checks = snapshot.checks || {};
  const ids = ["vm", "vm_agent", ...networkIds.filter(id => id !== "clash_connections"), "dns_isolation", "ipv6_isolation", "guest_tz"];
  const active = checks.clash_connections;
  const blocker = ids.find(id => checks[id]?.status !== "pass") ||
    (active?.status === "pass" || (active?.status === "not_run" && active.value === 0) ? null : "clash_connections");
  return {
    basis: JSON.stringify(ids.map(id => {
      const {status, value, pid, fingerprint} = checks[id] || {};
      return [status, value, pid, fingerprint];
    })),
    observed: active?.fingerprint,
    blocker, known: !blocker
  };
}
function formatEgressRegion(meta) {
  if (!meta || typeof meta !== "object") return "";
  return [meta.country, meta.region, meta.city].filter(v => typeof v === "string" && v.trim()).join(" · ");
}
export function timezoneState(sample, local) {
  const guest = local?.checks?.guest_tz;
  const zones = [sample.expected?.timezone, sample.actual?.timezone, guest?.system_tz];
  if (new Set(zones.filter(Boolean)).size > 1) return "mismatch";
  if (!zones.every(Boolean)) return "unknown";
  return guest.status === "pass" ? "matched" : "attention";
}
function computeTriTimezoneStatus(sample, local) {
  const expectedTz = sample.expected?.timezone;
  const actualTz = sample.actual?.timezone;
  const guestCheck = local?.checks?.guest_tz;
  const guestTz = guestCheck?.system_tz;
  if (!actualTz || !expectedTz) return "缺少出口或预期时区，无法比对";
  if (!guestTz) {
    return expectedTz === actualTz
      ? "预期与出口一致（" + expectedTz + "），客机时区暂未取得"
      : "预期（" + expectedTz + "）与出口（" + actualTz + "）不一致";
  }
  const state = timezoneState(sample, local);
  if (state === "matched") {
    return "一致（" + expectedTz + "）";
  }
  if (state === "attention") {
    return "三方 IANA 时区均为 " + expectedTz + "，但客机内部时区检查存在偏差";
  }
  return "不一致（预期 " + expectedTz + " / 客机 " + guestTz + " / 出口 " + actualTz + "）";
}

function normalizeSignalStatus(sig) {
  const raw = sig?.status;
  if (raw === true || raw === "hit" || raw === "matched" || raw === "flagged" || raw === "detected" || raw === "fail") return "hit";
  if (raw === false || raw === "clear" || raw === "miss" || raw === "none" || raw === "ok" || raw === "pass") return "clear";
  if (raw === "local_only" || raw === "skipped_local" || raw === "not_sampled_local" || raw === "skipped") return "local_only";
  return "unknown";
}
function signalBadgeInfo(status) {
  if (status === "hit") return ["命中", "warn"];
  if (status === "clear") return ["未命中", "pass"];
  if (status === "local_only") return ["仅本地", "local"];
  return ["未采样", "unknown"];
}
function normalizeEnvStatus(item) {
  const raw = typeof item === "string" ? item : (item?.status ?? item?.state ?? item?.result);
  if (raw === "clear" || raw === "pass" || raw === "ok" || raw === false) return "clear";
  if (raw === "hit" || raw === "detected" || raw === "fail" || raw === true) return "hit";
  if (raw === "na" || raw === "not_applicable") return "na";
  return "unknown";
}
function envBadgeInfo(status) {
  if (status === "clear") return ["正常", "pass"];
  if (status === "hit") return ["命中", "warn"];
  if (status === "na") return ["不适用", "local"];
  return ["未采样", "unknown"];
}
function formatRawSignalValue(sig) {
  const raw = sig?.raw !== undefined ? sig.raw : sig?.value;
  if (raw === undefined || raw === null || raw === "") return "—";
  if (Array.isArray(raw)) return raw.length ? raw.join(", ") : "空列表";
  if (typeof raw === "object") {
    try { return JSON.stringify(raw); } catch { return String(raw); }
  }
  return String(raw);
}
function extractAuditSignals(audit) {
  if (Array.isArray(audit?.signals)) {
    return audit.signals.map(s => ({ ...(s || {}), id: s?.id || s?.key || s?.name || "" }));
  }
  if (audit?.signals && typeof audit.signals === "object") {
    return Object.entries(audit.signals).map(([id, s]) => ({ id, ...(s || {}) }));
  }
  return [];
}
function extractEnvChecksMap(audit) {
  const raw = audit?.env_checks;
  const map = new Map();
  if (Array.isArray(raw)) {
    for (const item of raw) {
      if (item && (item.id || item.key || item.name)) {
        map.set(item.id || item.key || item.name, item);
      }
    }
  } else if (raw && typeof raw === "object") {
    for (const [k, v] of Object.entries(raw)) {
      map.set(k, v);
    }
  }
  return map;
}
function bandLabel(score, band) {
  if (band === "low" || band === "low_risk" || (typeof score === "number" && score <= 30)) {
    return ["低风险 0–30", "pass"];
  }
  if (band === "medium" || band === "medium_risk" || (typeof score === "number" && score <= 60)) {
    return ["中风险 31–60", "warn"];
  }
  return ["高风险 61–100", "fail"];
}
function incompleteReasonText(audit) {
  const note = audit?.coverage?.note;
  if (note && Object.hasOwn(text, note)) return text[note];
  if (audit?.mode === "local") return "仅本地模式未测公网 STUN";
  return note ? String(note) : "部分项目未能采样";
}

function egressTitle(sample) {
  if (sample.status === "pass") return "VPS 出口可用";
  if (sample.reachability === "unreachable") return "VPS 出口链路不可用";
  if (sample.actual?.ip && sample.expected?.ip && sample.actual.ip !== sample.expected.ip) return "公网可达，出口 IP 不匹配";
  if (sample.status === "fail") return "公网可达，时区不匹配";
  if (sample.reachability === "reachable") return "公网可达，出口 IP 待确认";
  return sample.status === "not_run" ? "未检测" : "出口状态未知";
}


export {
  label, time, egressTitle,
  badgeText, labels, signalLabels, envCheckMeta, runtimeIds, networkIds, guestIds,
  allCheckIds, gatedRuntimeIds, gatedGuestIds, isolationIds, isIssueStatus,
  buildCheckDetails, checkScopeText, computeTriTimezoneStatus, formatEgressRegion,
  extractAuditSignals, extractEnvChecksMap, normalizeSignalStatus, signalBadgeInfo,
  normalizeEnvStatus, envBadgeInfo, formatRawSignalValue, bandLabel, incompleteReasonText
};

// Each mounted detail owns its samples, operation monitor and requests.
export function createPanel(env, probeOnOpen = true) {
  const controller = new AbortController();
  const { signal } = controller;
  async function request(path, write = false) {
    const data = await panelRequest(path, env, signal, write);
    signal.throwIfAborted();
    return data;
  }

  let pairingRequest;
  let pairingTimer;
  let pairingLoaded = false;
  let instance;
  let checking = false;
  let pairingError = "";
  let local = null;
  let recordError = false;
  let controlBlocked = false;
  let lastSample = null;
  let openingEgress = probeOnOpen;
  let sampleExpiryTimer;
  let firefoxAudit = null;
  let busy = "";
  let localError = "";
  let probeError = "";
  let panelGeneration = null;
  let activeOperation = null;
  let externalLock = false;
  let externalLockSeenAt = 0;
  let opSubmitting = false;
  let confirmingStop = false;
  let opError = null;
  let opPollTimer = null;
  let opTickTimer = null;
  let opPollFailures = 0;
  let opFloorElapsed = 0;
  let pendingRefreshAfterOp = false;
  let pendingPreserveProbeError = false;
  function isServerWritable() {
    if (mode !== "console" && mode !== "control") return false;
    if (local?.panel && typeof local.panel.writable === "boolean") {
      return local.panel.writable;
    }
    return true;
  }
  function canControlVm() {
    return !controlBlocked && isServerWritable() && Boolean(writeToken);
  }
  function isOpRunning() {
    return Boolean(activeOperation?.state === "running" || externalLock);
  }
  function currentOpElapsed() {
    if (activeOperation) {
      const startedMs = activeOperation.started_at ? Date.parse(activeOperation.started_at) : NaN;
      const wall = Number.isFinite(startedMs) ? Math.max(0, Math.floor((Date.now() - startedMs) / 1000)) : 0;
      const server = typeof activeOperation.elapsed_sec === "number" ? Math.max(0, Math.floor(activeOperation.elapsed_sec)) : 0;
      opFloorElapsed = Math.max(opFloorElapsed, server);
      return Math.max(opFloorElapsed, wall);
    }
    if (externalLock) {
      if (!externalLockSeenAt) externalLockSeenAt = Date.now();
      return Math.max(0, Math.floor((Date.now() - externalLockSeenAt) / 1000));
    }
    return 0;
  }
  const listeners = new Set();
  let snapshot;
  function render() {
    if (signal.aborted) return;
    const pairing = {item: instance, checking, error: pairingError, canVerify: canVerifyPairing(), verify: verifyPairing};
    const blocker = !recordError && local?.checks?.vm?.status === "pass" && routeContext(local).blocker;
    snapshot = {pairing, markPreviousSamples, probe, setAutoEgress, runFirefoxAudit, startVmOperation, dismissOperationError,
      local, recordError, lastSample, firefoxAudit, busy, localError, probeError, opError,
      isolationWarning: Boolean(blocker), isolationReason: blocker ? labels[blocker][0] : "",
      activeOperation, externalLock, opSubmitting, confirmingStop, elapsed: currentOpElapsed(),
      writable: isServerWritable(), canControl: canControlVm(), opRunning: isOpRunning()};
    for (const listener of listeners) listener();
  }
  render();

  // The combined test samples both channels separately from the detailed panel.
  function markPreviousSamples() {
    if (lastSample) lastSample.stale = true;
    if (firefoxAudit) firefoxAudit.stale = true;
    render();
  }

  function subscribe(listener) {
    listeners.add(listener);
    return () => listeners.delete(listener);
  }
  function getSnapshot() { return snapshot; }

  function canVerifyPairing() {
    return Boolean(!recordError && pairingLoaded && instance?.deployed && instance.state !== "running" && !confirmingStop &&
      !opSubmitting && !isOpRunning() && !localError && local?.checks?.vm?.status === "pass" &&
      (panelGeneration === null || local.panel?.generation === panelGeneration));
  }

  function invalidatePairing() {
    pairingRequest?.abort();
    pairingRequest = undefined;
    pairingLoaded = false;
    clearTimeout(pairingTimer);
    checking = false;
    pairingError = "";
    if (instance) instance = {...instance, pairing: "unverified", checked_at:undefined, expired:false};
  }

  // The operation endpoint checks the local lifecycle lock and generation without SSH or egress.
  async function sameLifecycle(scope) {
    const data = await api("panel/operation", {env}, scope);
    if (scope.aborted) return false;
    if (data.operation?.state === "running" || data.external_lock) {
      activeOperation = data.operation;
      externalLock = Boolean(data.external_lock);
      confirmingStop = false;
      startOpMonitoring();
      render();
      return false;
    }
    if (typeof data.generation === "number" && typeof local?.panel?.generation === "number" &&
        data.generation !== local.panel.generation) {
      invalidatePairing();
      render();
      refresh({forceAfterOp: true});
      return false;
    }
    return true;
  }

  async function syncPairing() {
    pairingRequest = new AbortController();
    const scope = pairingRequest.signal;
    async function watch() {
      try {
        if (!await sameLifecycle(scope)) return;
        if (instance && !checking) {
          const previous = instance;
          const summary = await api("panel/summary", {env}, scope);
          if (scope.aborted) return;
          if (!checking && previous === instance) {
            instance = {...instance, pairing:summaryPairing(summary, false),
              checked_at:summary.checked_at, expired:summary.expired};
            render();
          }
        }
      } catch {
        if (scope.aborted) return;
        if (instance) instance = {...instance, pairing: "unverified", checked_at:undefined, expired:false};
        render();
      }
      if (!scope.aborted) pairingTimer = setTimeout(watch, 5000);
    }
    if (local && !localError) pairingTimer = setTimeout(watch, 5000);
    try {
      const items = await instances(scope);
      if (scope.aborted) return;
      const item = items.find(item => item.env === env);
      if (item?.pairing === "ready" && local && !localError && !await sameLifecycle(scope)) return;
      if (scope.aborted) return;
      instance = item;
      pairingLoaded = true;
      if (!instance) pairingError = "未找到此实例的部署信息。";
    } catch (error) {
      if (scope.aborted) return;
      pairingError = error.message;
    }
    render();
  }

  async function verifyPairing() {
    if (!canVerifyPairing() || checking) return;
    const scope = pairingRequest.signal;
    checking = true;
    pairingError = "";
    render();
    try {
      const result = await api("ready", {env}, scope);
      scope.throwIfAborted();
      if (!await sameLifecycle(scope) || scope.aborted) return;
      if (result.pairing === "ready" && lastSample?.status === "fail") lastSample.stale = true;
      instance = {...instance, pairing: result.pairing, checked_at:result.checked_at, expired:false};
    } catch (error) {
      if (scope.aborted) return;
      instance = {...instance, pairing: "unverified", checked_at:undefined, expired:false};
      pairingError = error.message;
    } finally {
      if (!scope.aborted) {
        checking = false;
        render();
      }
    }
  }

  function askStop() {
    if (!canControlVm() || isOpRunning() || opSubmitting || busy) return;
    confirmingStop = true;
    render();
  }
  function cancelStop() { confirmingStop = false; render(); }
  function dismissOperationError() { opError = null; render(); }
  function updateGeneration(nextGen) {
    if (typeof nextGen !== "number" || !Number.isFinite(nextGen)) return false;
    if (panelGeneration === null) {
      panelGeneration = nextGen;
      return false;
    }
    if (nextGen <= panelGeneration) return false;
    panelGeneration = nextGen;
    if (lastSample) lastSample.stale = true;
    if (firefoxAudit) firefoxAudit.stale = true;
    return true;
  }

  function handleOperationInProgress(payload) {
    updateGeneration(payload?.generation);
    if (payload?.stale === true) {
      if (lastSample) lastSample.stale = true;
      if (firefoxAudit) firefoxAudit.stale = true;
    }
    const opRunningNow = Boolean(payload?.operation?.state === "running" || payload?.external_lock);
    if (opRunningNow) {
      probeError = "operation_in_progress";
      activeOperation = payload?.operation || activeOperation;
      externalLock = Boolean(payload?.external_lock);
      if (externalLock && !externalLockSeenAt) externalLockSeenAt = Date.now();
      startOpMonitoring();
    } else if (payload?.stale === true) {
      probeError = "stale_due_to_lifecycle";
      pendingRefreshAfterOp = true;
      pendingPreserveProbeError = true;
    } else {
      probeError = "operation_in_progress";
      pendingRefreshAfterOp = true;
    }
  }

  function stopOpTimers() {
    if (opPollTimer) {
      clearTimeout(opPollTimer);
      opPollTimer = null;
    }
    if (opTickTimer) {
      clearInterval(opTickTimer);
      opTickTimer = null;
    }
  }

  function startOpMonitoring() {
    if (signal.aborted) return;
    invalidatePairing();
    if (!opTickTimer) {
      opTickTimer = setInterval(() => {
        if (isOpRunning()) render();
      }, 1000);
    }
    if (!opPollTimer) {
      opPollTimer = setTimeout(pollOperation, 1500);
    }
  }

  async function pollOperation() {
    opPollTimer = null;
    if (!isOpRunning()) {
      stopOpTimers();
      return;
    }
    try {
      const data = await request("/api/operation");
      opPollFailures = 0;
      updateGeneration(data.generation);
      const op = data.operation || null;
      const ext = Boolean(data.external_lock);
      if (op?.state === "running" || ext) {
        activeOperation = op;
        externalLock = ext;
        if (ext && !externalLockSeenAt) externalLockSeenAt = Date.now();
        render();
        opPollTimer = setTimeout(pollOperation, 1500);
        return;
      }

      stopOpTimers();
      activeOperation = null;
      externalLock = false;
      externalLockSeenAt = 0;
      opFloorElapsed = 0;
      if (lastSample) lastSample.stale = true;
      if (firefoxAudit) firefoxAudit.stale = true;
      if (op && op.state === "failed") {
        opError = {
          code: op.error || (op.action === "vm_stop" ? "stop_failed" : "start_failed"),
          action: op.action,
          finished_at: op.finished_at
        };
      } else if (op && op.state === "succeeded") {
        opError = null;
      }
      await refresh({forceAfterOp: true});
    } catch {
      opPollFailures += 1;
      if (!signal.aborted && opPollFailures < 5 && isOpRunning()) {
        opPollTimer = setTimeout(pollOperation, 2000);
        return;
      }
      stopOpTimers();
      const failedAction = activeOperation?.action || "vm_start";
      activeOperation = null;
      externalLock = false;
      externalLockSeenAt = 0;
      opFloorElapsed = 0;
      opError = {code: "op_poll_lost", action: failedAction};
      render();
    }
  }

  async function startVmOperation(action) {
    if (!canControlVm() || isOpRunning() || busy || opSubmitting) return;
    if (action === "vm_stop" ? !confirmingStop : recordError) return;
    confirmingStop = false;
    opError = null;
    probeError = "";
    invalidatePairing();
    opSubmitting = true;
    render();

    const endpoint = action === "vm_stop" ? "/api/vm/stop" : "/api/vm/start";
    try {
      const data = await request(endpoint, true);
      updateGeneration(data.generation);
      if (data.operation?.state === "running" || data.external_lock) {
        activeOperation = data.operation || null;
        externalLock = Boolean(data.external_lock);
        externalLockSeenAt = externalLock ? Date.now() : 0;
        opFloorElapsed = 0;
        opPollFailures = 0;
        startOpMonitoring();
      } else {
        if (lastSample) lastSample.stale = true;
        if (firefoxAudit) firefoxAudit.stale = true;
        if (data.operation?.state === "failed") {
          opError = {code: data.operation.error || (action === "vm_stop" ? "stop_failed" : "start_failed"), action};
        }
        await refresh({forceAfterOp: true});
      }
    } catch (error) {
      const payload = error.payload;
      if (error.status === 409 && payload?.error === "operation_in_progress") {
        updateGeneration(payload.generation);
        if (payload?.operation?.state === "running" || payload?.external_lock) {
          activeOperation = payload.operation || null;
          externalLock = Boolean(payload.external_lock);
          externalLockSeenAt = externalLock ? Date.now() : 0;
          opFloorElapsed = 0;
          opPollFailures = 0;
          startOpMonitoring();
        } else {
          pendingRefreshAfterOp = true;
        }
      } else {
        if (payload?.error === "write_forbidden" && !signal.aborted) forgetToken();
        const code = Object.hasOwn(text, error.message)
          ? error.message
          : (action === "vm_stop" ? "stop_failed" : "start_failed");
        opError = {code, action};
        if (env && canControlVm()) pendingRefreshAfterOp = true;
      }
    } finally {
      opSubmitting = false;
      render();
      if (pendingRefreshAfterOp && !busy) {
        pendingRefreshAfterOp = false;
        const preserve = pendingPreserveProbeError;
        pendingPreserveProbeError = false;
        refresh({forceAfterOp: true, preserveProbeError: preserve});
      }
    }
  }

  async function refresh({forceAfterOp = false, staleRetries = 0, preserveProbeError = false} = {}) {
    if (signal.aborted) return;
    if (busy) {
      if (forceAfterOp) {
        pendingRefreshAfterOp = true;
        if (preserveProbeError) pendingPreserveProbeError = true;
      }
      return;
    }
    invalidatePairing();
    const prevGen = panelGeneration;
    let retryStaleCount = null;
    busy = "refresh";
    if (!local) localError = "";
    if (!preserveProbeError) probeError = "";
    render();
    try {
      const next = await request("/api/status");
      controlBlocked = false;
      recordError = next.record_error === true;
      const sampleGen = next.panel?.generation;
      const curGen = next.panel?.current_generation ?? sampleGen;
      const isStale = next.stale === true ||
        (typeof sampleGen === "number" && prevGen !== null && sampleGen < prevGen) ||
        (typeof sampleGen === "number" && panelGeneration !== null && sampleGen < panelGeneration);

      updateGeneration(curGen);

      if (next.operation?.state === "running" || next.external_lock) {
        activeOperation = next.operation || null;
        externalLock = Boolean(next.external_lock);
        if (externalLock && !externalLockSeenAt) externalLockSeenAt = Date.now();
        confirmingStop = false;
        opPollFailures = 0;
        startOpMonitoring();
      }

      if (isStale) {
        if (lastSample) lastSample.stale = true;
        if (firefoxAudit) firefoxAudit.stale = true;
        if (!isOpRunning()) {
          if (staleRetries < 2) {
            retryStaleCount = staleRetries + 1;
          } else {
            localError = "stale_snapshot";
          }
        }
      } else {
        const current = routeContext(next);
        if (!lastSample && next.last_egress) {
          lastSample = {...next.last_egress, context: current, stale: true};
        }
        for (const sample of [lastSample, firefoxAudit]) {
          const previous = sample?.context;
          if (!previous) continue;
          if (!current.known || current.basis !== previous.basis ||
              (current.observed && previous.observed && current.observed !== previous.observed)) {
            sample.stale = true;
          } else if (current.observed) {
            previous.observed = current.observed;
          }
        }
        if (firefoxAudit) {
          const nextVmPass = next.checks?.vm?.status === "pass";
          const nextBrowserActive = next.checks?.browser?.value === "active";
          const nextInv = next.checks?.browser?.invocation_id || null;
          const prevInv = firefoxAudit.invocation_id || null;
          const sessionChanged = firefoxAudit.temporary_session
            ? next.checks?.browser?.value !== "inactive"
            : !nextBrowserActive || (prevInv && nextInv !== prevInv);
          if (!nextVmPass || sessionChanged) {
            firefoxAudit.stale = true;
          }
        }
        local = next;
        localError = "";
        if (next.checks?.vm?.status === "stopped") confirmingStop = false;
      }
    } catch (error) {
      if (error.payload?.record_error) recordError = true;
      if (error.payload?.control_blocked) {
        controlBlocked = true;
        recordError = false;
        confirmingStop = false;
      }
      localError = error.payload?.control_blocked || Object.hasOwn(text, error.message) ? error.message : "collector_unavailable";
      if (lastSample) lastSample.stale = true;
      if (firefoxAudit) firefoxAudit.stale = true;
    } finally {
      busy = "";
      if (env && !recordError && !isOpRunning() && !pendingRefreshAfterOp && retryStaleCount === null) syncPairing();
      render();
      if (pendingRefreshAfterOp) {
        pendingRefreshAfterOp = false;
        const preserve = pendingPreserveProbeError;
        pendingPreserveProbeError = false;
        refresh({forceAfterOp: true, preserveProbeError: preserve});
      } else if (retryStaleCount !== null) {
        refresh({staleRetries: retryStaleCount, preserveProbeError});
      } else if (openingEgress && !localError && local && !isOpRunning()) {
        openingEgress = false;
        if (canControlVm() && local.panel?.auto_egress && routeContext(local).known) probe(true);
      }
    }
  }

  async function probe(automatic = false) {
    if (recordError || busy || opSubmitting || isOpRunning() || localError || local?.checks?.vm?.status !== "pass") return;
    const startGen = panelGeneration;
    busy = "probe";
    probeError = "";
    render();
    try {
      const result = await request(automatic ? "/api/egress/auto" : "/api/egress", canControlVm());
      if (typeof result.generation === "number" && startGen !== null && result.generation !== startGen) {
        updateGeneration(result.generation);
        return;
      }
      if (startGen !== null && panelGeneration !== startGen) return;
      if (typeof result.generation === "number") updateGeneration(result.generation);
      lastSample = result;
      lastSample.context = routeContext(local);
      if (!lastSample.context.known) lastSample.stale = true;
      if (env && result.status === "fail") {
        invalidatePairing();
        syncPairing();
      }
      clearTimeout(sampleExpiryTimer);
      sampleExpiryTimer = setTimeout(render, 300001);
      if (result.history_saved === false) probeError = "检测完成，上次检测结果未能保存";
    } catch (error) {
      if (error.status === 409 && error.payload?.error === "operation_in_progress") {
        handleOperationInProgress(error.payload);
      } else if (startGen !== null && panelGeneration !== startGen) {
        return;
      } else if (error.message === "isolation_unverified") {
        probeError = error.message;
        if (lastSample) lastSample.stale = true;
        invalidatePairing();
        pendingRefreshAfterOp = pendingPreserveProbeError = true;
      } else if (error.message === "busy") {
        probeError = "busy";
      } else {
        lastSample = {
          status: "unknown",
          checked_at: new Date().toISOString(),
          context: routeContext(local),
          reason: Object.hasOwn(text, error.message) ? error.message : "collector_unavailable"
        };
      }
    } finally {
      busy = "";
      render();
      if (pendingRefreshAfterOp) {
        pendingRefreshAfterOp = false;
        const preserve = pendingPreserveProbeError;
        pendingPreserveProbeError = false;
        refresh({forceAfterOp: true, preserveProbeError: preserve});
      }
    }
  }

  async function runFirefoxAudit(mode) {
    if (recordError || busy || opSubmitting || isOpRunning() || localError || local?.checks?.vm?.status !== "pass") return;
    if (mode === "stun" && !routeContext(local).known) return;
    const startGen = panelGeneration;
    const startInv = local?.checks?.browser?.invocation_id || null;
    busy = mode === "stun" ? "firefox-stun" : "firefox-local";
    probeError = "";
    render();
    const endpoint = mode === "stun" ? "/api/firefox-audit-stun" : "/api/firefox-audit";
    try {
      const result = await request(endpoint, canControlVm());
      if (result.reason === "isolation_unverified") throw new Error(result.reason);
      if (typeof result.generation === "number" && startGen !== null && result.generation !== startGen) {
        updateGeneration(result.generation);
        return;
      }
      if (startGen !== null && panelGeneration !== startGen) return;
      if (typeof result.generation === "number") updateGeneration(result.generation);
      if (local?.checks) {
        if (result.status === "ok" && !result.temporary_session) {
          local.checks.browser = {
            ...(local.checks.browser || {}),
            status: "info",
            value: "active",
            ...(result.invocation_id ? {invocation_id: result.invocation_id} : {})
          };
        } else if (result.temporary_session || (result.status === "not_run" && result.reason === "browser_not_running")) {
          const nextBrowser = {...(local.checks.browser || {}), status: "info", value: "inactive"};
          delete nextBrowser.invocation_id;
          local.checks.browser = nextBrowser;
        }
      }
      firefoxAudit = {
        ...result,
        mode,
        context: routeContext(local),
        webrtc: result.mode === mode ? result.webrtc : null,
        checked_at: result.checked_at || new Date().toISOString(),
        invocation_id: result.invocation_id || startInv,
        stale: false
      };
    } catch (error) {
      if (error.status === 409 && error.payload?.error === "operation_in_progress") {
        handleOperationInProgress(error.payload);
      } else if (startGen !== null && panelGeneration !== startGen) {
        return;
      } else if (error.message === "isolation_unverified") {
        probeError = error.message;
        if (firefoxAudit) firefoxAudit.stale = true;
        if (lastSample) lastSample.stale = true;
        pendingRefreshAfterOp = pendingPreserveProbeError = true;
      } else if (error.message === "busy") {
        probeError = "busy";
      } else {
        firefoxAudit = {
          status: "error",
          mode,
          checked_at: new Date().toISOString(),
          reason: Object.hasOwn(text, error.message) ? error.message : "audit_failed"
        };
      }
    } finally {
      busy = "";
      render();
      if (pendingRefreshAfterOp) {
        pendingRefreshAfterOp = false;
        const preserve = pendingPreserveProbeError;
        pendingPreserveProbeError = false;
        refresh({forceAfterOp: true, preserveProbeError: preserve});
      }
    }
  }


  async function setAutoEgress(enabled) {
    if (recordError || !local || !canControlVm() || busy || opSubmitting || isOpRunning()) return;
    busy = "preference";
    probeError = "";
    render();
    try {
      const data = await request("/api/egress/auto/" + (enabled ? "on" : "off"), true);
      local.panel.auto_egress = data.auto_egress;
    } catch {
      probeError = "preference_failed";
    } finally {
      busy = "";
      render();
    }
  }

  function dispose() {
    controller.abort();
    invalidatePairing();
    stopOpTimers();
    clearTimeout(sampleExpiryTimer);
    listeners.clear();
  }
  return {subscribe, getSnapshot, refresh, askStop, cancelStop, dispose};
}
