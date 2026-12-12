#!/usr/bin/env python3
"""Ephemeral guest Firefox fingerprint audit and FuckClaude CN-profile scorer.

Attribution & Licenses:
- Regional signal definitions, weights, font lists, browser/device regexes,
  unweighted environment checks, and CN-profile scoring formulas are ported
  from LinXiaoTao/FuckClaude (commit 14df45a3beaf940a99312cdaed667f9a01acf4f7):
    MIT License
    Copyright (c) 2026 LinXiaoTao (https://github.com/LinXiaoTao/FuckClaude)
    Permission is hereby granted, free of charge, to any person obtaining a copy
    of this software and associated documentation files (the "Software"), to deal
    in the Software without restriction, including without limitation the rights
    to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
    copies of the Software, and to permit persons to whom the Software is
    furnished to do so, subject to the following conditions:
    The above copyright notice and this permission notice shall be included in all
    copies or substantial portions of the Software.
    THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
    IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
    FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
    AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
    LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
    OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
    SOFTWARE.
- Ephemeral local diagnostic document design and WebGL renderer classification
  are inspired by Lee-xeo/Claude-Cage (browser-check.html / device-observation.mjs).
"""

import argparse
import json
import math
import os
from pathlib import Path
import re
import shlex
import subprocess
import sys
from zoneinfo import ZoneInfo


CN_TIMEZONES = (
    "Asia/Shanghai",
    "Asia/Urumqi",
    "Asia/Chongqing",
    "Asia/Chungking",
    "Asia/Harbin",
    "Asia/Kashgar",
)
GREATER_CN_TIMEZONES = ("Asia/Hong_Kong", "Asia/Macau")

FONTS_SC = (
    "Microsoft YaHei",
    "Microsoft YaHei UI",
    "SimSun",
    "NSimSun",
    "SimHei",
    "KaiTi",
    "FangSong",
    "DengXian",
    "PingFang SC",
    "Hiragino Sans GB",
    "STHeiti",
    "STSong",
    "Songti SC",
    "Source Han Sans CN",
    "Source Han Sans SC",
    "Noto Sans CJK SC",
    "Noto Serif CJK SC",
    "WenQuanYi Micro Hei",
    "WenQuanYi Zen Hei",
)
FONTS_TC = (
    "Microsoft JhengHei",
    "PMingLiU",
    "MingLiU",
    "DFKai-SB",
    "PingFang TC",
    "PingFang HK",
    "Source Han Sans TW",
    "Noto Sans CJK TC",
)
FONTS_CN_VENDOR = (
    "MiSans",
    "MIUI",
    "HarmonyOS Sans SC",
    "HarmonyOS Sans",
    "HONOR Sans",
    "OPPO Sans",
    "vivo Sans",
    "Alibaba PuHuiTi",
    "Alibaba Sans",
    "DingTalk JinBuTi",
    "Douyin Sans",
    "HYQiHei",
    "FZShuSong-Z01S",
    "FZKai-Z03S",
    "FZHei-B01S",
    "FZFangSong-Z02S",
)

CN_BROWSER_PATTERNS = (
    (re.compile(r"micromessenger|wxwork", re.I), "WeChat"),
    (re.compile(r"mqqbrowser|qqbrowser|\bqq/", re.I), "QQ Browser"),
    (re.compile(r"quark", re.I), "Quark"),
    (re.compile(r"ucbrowser|ucweb", re.I), "UC Browser"),
    (re.compile(r"baiduboxapp|bidubrowser|baidubrowser", re.I), "Baidu"),
    (re.compile(r"miuibrowser|xiaomi/|mibrowser", re.I), "Mi Browser"),
    (re.compile(r"huaweibrowser", re.I), "Huawei Browser"),
    (re.compile(r"heytapbrowser|oppobrowser", re.I), "HeyTap (OPPO)"),
    (re.compile(r"vivobrowser", re.I), "vivo Browser"),
    (re.compile(r"sogoumobilebrowser|\bmetasr\b|\bse 2\.x\b", re.I), "Sogou"),
    (re.compile(r"maxthon", re.I), "Maxthon"),
    (re.compile(r"360se|360ee|qihoobrowser|\bqhbrowser\b", re.I), "360 Browser"),
    (re.compile(r"2345explorer|2345browser", re.I), "2345"),
    (re.compile(r"lbbrowser", re.I), "Liebao"),
    (re.compile(r"theworld", re.I), "TheWorld"),
    (re.compile(r"aweme|bytedancewebview|newsarticle|toutiaomicroapp", re.I), "Douyin / Toutiao"),
    (re.compile(r"alipayclient", re.I), "Alipay"),
    (re.compile(r"dingtalk", re.I), "DingTalk"),
    (re.compile(r"weibo", re.I), "Weibo"),
    (re.compile(r"xiaohongshu|xhsminiapp", re.I), "Xiaohongshu"),
    (re.compile(r"\bbilibili\b", re.I), "Bilibili"),
)

CN_DEVICE_PATTERNS = (
    (re.compile(r"harmonyos|openharmony", re.I), "HarmonyOS", 1.0),
    (re.compile(r"huawei|\bhonor\b", re.I), "Huawei / Honor", 0.8),
    (re.compile(r"meizu", re.I), "Meizu", 0.8),
    (re.compile(r"nubia|\bzte\b", re.I), "ZTE / nubia", 0.7),
    (re.compile(r"xiaomi|redmi|\bpoco\b|\bm2\d{3}[a-z0-9]+\b", re.I), "Xiaomi", 0.6),
    (re.compile(r"oppo|\bpd[a-z]m\d{2}\b", re.I), "OPPO", 0.6),
    (re.compile(r"vivo|\bv2\d{3}[a-z]{1,2}\b", re.I), "vivo", 0.6),
    (re.compile(r"realme|\brmx\d{4}\b", re.I), "realme", 0.6),
    (re.compile(r"oneplus", re.I), "OnePlus", 0.6),
    (re.compile(r"\blenovo\b|\bzuk\b", re.I), "Lenovo", 0.5),
)

WEIGHTS_CN = (
    ("timezone", 24, True, "系统时区"),
    ("language", 18, False, "浏览器语言"),
    ("fonts", 14, False, "中文字体指纹"),
    ("vendorFonts", 10, False, "国产厂商字体"),
    ("webrtcLeak", 10, False, "WebRTC 泄漏探测"),
    ("cnBrowser", 8, False, "国产浏览器特征"),
    ("deviceVendor", 6, False, "国产设备厂商"),
    ("intlLocale", 4, False, "Intl 区域格式化"),
    ("timezoneOffset", 3, False, "UTC 时区偏移"),
    ("emoji", 3, False, "Emoji 渲染特征"),
)

SOFTWARE_RENDERER_RE = re.compile(r"swiftshader|llvmpipe|softpipe|software|\bwarp\b|basic render", re.I)
VIRTUAL_RENDERER_RE = re.compile(r"virgl|paravirtual|virtio", re.I)
ALLOWED_WEBRTC_LABELS = frozenset(("mdns", "private_ip", "public_ip"))


GUEST_COLLECTOR_SOURCE = r'''
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import re
import secrets
import select
import subprocess
import sys
import threading

mode = sys.argv[1] if len(sys.argv) > 1 and sys.argv[1] in ("local", "stun") else "local"
home_dir = Path.home()
session_script = home_dir / ".local/bin/claude-browser-session.sh"
systemd_env = {**os.environ, "XDG_RUNTIME_DIR": os.environ.get("XDG_RUNTIME_DIR") or f"/run/user/{os.getuid()}"}
inv_re = re.compile(r"^[A-Za-z0-9_-]{1,64}$")

def get_invocation_id():
    try:
        proc = subprocess.run(
            ["systemctl", "--user", "show", "-p", "InvocationID", "--value", "claude-browser.service"],
            capture_output=True, text=True, timeout=5, env=systemd_env,
        )
        if proc.returncode != 0:
            return ""
        val = proc.stdout.strip()
        if not inv_re.fullmatch(val) or val == "00000000000000000000000000000000":
            return ""
        return val
    except Exception:
        return ""

secret_path_id = secrets.token_hex(24)
csp_nonce = secrets.token_urlsafe(18)

FONTS_SC_JS = json.dumps([
    "Microsoft YaHei", "Microsoft YaHei UI", "SimSun", "NSimSun", "SimHei",
    "KaiTi", "FangSong", "DengXian", "PingFang SC", "Hiragino Sans GB",
    "STHeiti", "STSong", "Songti SC", "Source Han Sans CN", "Source Han Sans SC",
    "Noto Sans CJK SC", "Noto Serif CJK SC", "WenQuanYi Micro Hei", "WenQuanYi Zen Hei",
])
FONTS_TC_JS = json.dumps([
    "Microsoft JhengHei", "PMingLiU", "MingLiU", "DFKai-SB",
    "PingFang TC", "PingFang HK", "Source Han Sans TW", "Noto Sans CJK TC",
])
FONTS_CN_VENDOR_JS = json.dumps([
    "MiSans", "MIUI", "HarmonyOS Sans SC", "HarmonyOS Sans", "HONOR Sans",
    "OPPO Sans", "vivo Sans", "Alibaba PuHuiTi", "Alibaba Sans", "DingTalk JinBuTi",
    "Douyin Sans", "HYQiHei", "FZShuSong-Z01S", "FZKai-Z03S", "FZHei-B01S", "FZFangSong-Z02S",
])

HTML_TEMPLATE = """<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<title>Guest Firefox Audit</title>
<style nonce="__CSP_NONCE__">
body { font-family: sans-serif; margin: 32px; color: #171717; background: #fff; }
p { font-size: 15px; line-height: 1.6; }
</style>
</head>
<body>
<p id="status">正在采样客机 Firefox 环境…</p>
<script nonce="__CSP_NONCE__">
"use strict";
(async function () {
  const pathId = __PATH_ID_JSON__;
  const mode = __MODE_JSON__;
  const FONTS_SC = __FONTS_SC__;
  const FONTS_TC = __FONTS_TC__;
  const FONTS_CN_VENDOR = __FONTS_CN_VENDOR__;
  const statusEl = document.getElementById("status");

  function probeFonts() {
    try {
      const canvas = document.createElement("canvas");
      const ctx = canvas.getContext("2d");
      if (!ctx) return { canvasAvailable: false, scFonts: [], tcFonts: [], vendorFonts: [] };
      const testString = "中文字体检测ABCabc012";
      const bases = ["monospace", "sans-serif", "serif"];
      const baseWidths = bases.map(base => {
        ctx.font = "72px " + base;
        return ctx.measureText(testString).width;
      });
      const available = font => bases.some((base, i) => {
        ctx.font = '72px "' + font + '", ' + base;
        return Math.abs(ctx.measureText(testString).width - baseWidths[i]) > 0.5;
      });
      return {
        canvasAvailable: true,
        scFonts: FONTS_SC.filter(available),
        tcFonts: FONTS_TC.filter(available),
        vendorFonts: FONTS_CN_VENDOR.filter(available),
      };
    } catch (_e) {
      return { canvasAvailable: false, scFonts: [], tcFonts: [], vendorFonts: [] };
    }
  }

  function classifyAddr(addr) {
    const clean = String(addr || "").trim();
    if (!clean) return null;
    if (/^(?:[a-z0-9_-]+\.)+local\.?$/i.test(clean)) return "mdns";
    if (clean.includes(":")) {
      let ip;
      try { ip = new URL("http://[" + clean + "]/").hostname.slice(1, -1); }
      catch { return null; }
      if (ip === "::") return null;
      if (ip.startsWith("::ffff:")) {
        const [hi, lo] = ip.slice(7).split(":").map(n => parseInt(n, 16));
        return classifyAddr([hi >> 8, hi & 255, lo >> 8, lo & 255].join("."));
      }
      return ip === "::1" || /^(?:fe[89ab]|f[cd])/i.test(ip) ? "private_ip" : "public_ip";
    }
    if (!/^\d{1,3}(?:\.\d{1,3}){3}$/.test(clean)) return null;
    const oct = clean.split(".").map(Number);
    if (oct.some(n => n > 255) || clean === "0.0.0.0") return null;
    const [a, b] = oct;
    return a === 10 || a === 127 || (a === 169 && b === 254) ||
      (a === 172 && b >= 16 && b <= 31) || (a === 192 && b === 168) ||
      (a === 100 && b >= 64 && b <= 127) ? "private_ip" : "public_ip";
  }

  function probeWebrtc() {
    if (typeof window === "undefined" || typeof window.RTCPeerConnection === "undefined") {
      return Promise.resolve({
        state: "api_unavailable",
        has_mdns: false,
        has_host_ip: false,
        has_srflx_ip: false,
        ip_count: 0,
        labels: [],
        gathering_state: "unavailable",
        timed_out: false,
        error: null,
      });
    }
    return new Promise(resolve => {
      let negotiated = false;
      let resolved = false;
      let pc = null;
      let hasMdns = false;
      let hasHostIp = false;
      let hasSrflxIp = false;
      let sawError = null;
      const seenIps = new Set();
      const labels = new Set();
      const timeoutMs = mode === "stun" ? 6000 : 1000;

      let timer = null;

      const finish = (timedOut, state = "ok") => {
        if (resolved) return;
        if (state === "ok" && !negotiated) {
          if (!timedOut) return;
          state = "error";
          sawError = "webrtc_setup_failed";
        }
        resolved = true;
        if (timer !== null) { clearTimeout(timer); timer = null; }
        const gState = pc ? String(pc.iceGatheringState || "unknown") : "unknown";
        try { if (pc) pc.close(); } catch (_e) {}
        resolve({
          state,
          has_mdns: hasMdns,
          has_host_ip: hasHostIp,
          has_srflx_ip: hasSrflxIp,
          ip_count: seenIps.size,
          labels: Array.from(labels),
          gathering_state: gState,
          timed_out: Boolean(timedOut),
          error: sawError,
        });
      };

      const failSetup = code => {
        sawError = code;
        finish(false, "error");
      };

      try {
        const cfg = mode === "stun"
          ? { iceServers: [{ urls: "stun:stun.l.google.com:19302" }, { urls: "stun:stun1.l.google.com:19302" }] }
          : { iceServers: [] };
        pc = new RTCPeerConnection(cfg);
        pc.onicecandidate = e => {
          if (e.candidate === null) {
            finish(false);
            return;
          }
          const c = e.candidate;
          if (c?.candidate === "") return;
          const parts = typeof c?.candidate === "string" ? c.candidate.trim().split(/\s+/) : [];
          const typ = parts[7] || c?.type;
          if (parts[6] !== "typ" || !["host", "srflx", "prflx", "relay"].includes(typ))
            sawError = "invalid_candidate";
          for (const addr of [parts[4], c?.address, c?.relatedAddress,
                              parts.includes("raddr") ? parts[parts.indexOf("raddr") + 1] : null]) {
            if (!addr || addr === "0.0.0.0" || addr === "::") continue;
            const label = classifyAddr(addr);
            if (!label) { sawError = "invalid_candidate"; continue; }
            labels.add(label);
            if (label === "mdns") hasMdns = true;
            else {
              seenIps.add(addr);
              if (typ === "srflx" || typ === "prflx") hasSrflxIp = true;
              if (typ === "host") hasHostIp = true;
            }
          }
          if (!classifyAddr(parts[4])) sawError = "invalid_candidate";
        };
        pc.onicegatheringstatechange = () => {
          if (pc.iceGatheringState === "complete") finish(false);
        };
        pc.onicecandidateerror = () => { sawError = "stun_error"; };
        pc.createDataChannel("");
        pc.createOffer()
          .then(sdp => (pc ? pc.setLocalDescription(sdp) : undefined))
          .then(() => {
            negotiated = true;
            if (pc.iceGatheringState === "complete") finish(false);
          })
          .catch(() => failSetup("webrtc_setup_failed"));
      } catch (_err) {
        failSetup("webrtc_failed");
        return;
      }
      if (!resolved) {
        timer = setTimeout(() => {
          const complete = Boolean(pc && pc.iceGatheringState === "complete");
          finish(!negotiated || !complete);
        }, timeoutMs);
      }
    });
  }

  async function probeEnvAndDevice() {
    const nav = navigator;
    const uaData = nav.userAgentData;
    const blink = uaData != null;
    const brands = Array.isArray(uaData?.brands) ? uaData.brands.map(b => String(b?.brand || "")).filter(Boolean) : [];
    let highModel = "";
    let highPlatform = "";
    try {
      if (uaData?.getHighEntropyValues) {
        const high = await Promise.race([
          uaData.getHighEntropyValues(["model", "platform", "platformVersion"]),
          new Promise(r => setTimeout(() => r(null), 500)),
        ]);
        if (high) {
          highModel = String(high.model || "");
          highPlatform = String(high.platform || "");
        }
      }
    } catch (_e) {}

    let permState = null;
    if (blink && nav.permissions?.query) {
      permState = await new Promise(resolve => {
        const timer = setTimeout(() => resolve(null), 800);
        nav.permissions.query({ name: "notifications" })
          .then(st => { clearTimeout(timer); resolve(String(st.state || "")); })
          .catch(() => { clearTimeout(timer); resolve(null); });
      });
    }

    let webglVendor = "";
    let webglRenderer = "";
    let webglState = "unavailable";
    for (const kind of ["webgl2", "webgl"]) {
      let gl = null;
      try {
        const c = document.createElement("canvas");
        c.width = 4; c.height = 4;
        gl = c.getContext(kind);
        if (!gl) continue;
        const dbg = gl.getExtension("WEBGL_debug_renderer_info");
        webglVendor = String(gl.getParameter(dbg ? dbg.UNMASKED_VENDOR_WEBGL : gl.VENDOR) || "").slice(0, 256);
        webglRenderer = String(gl.getParameter(dbg ? dbg.UNMASKED_RENDERER_WEBGL : gl.RENDERER) || "").slice(0, 256);
        webglState = "observed";
      } catch (_e) {
      } finally {
        try { gl?.getExtension("WEBGL_lose_context")?.loseContext(); } catch (_e2) {}
      }
      if (gl) break;
    }

    return {
      userAgent: String(nav.userAgent || ""),
      platform: String(nav.platform || ""),
      brands,
      highModel,
      highPlatform,
      env_probe: {
        webdriver: nav.webdriver === true,
        userAgent: String(nav.userAgent || ""),
        brands,
        blink,
        mobile: uaData?.mobile === true,
        hasChromeObject: "chrome" in window,
        notificationPermission: typeof Notification === "undefined" ? null : String(Notification.permission),
        permissionsState: permState,
      },
      device: {
        platform: String(nav.platform || ""),
        screen: {
          width: Number(screen.width) || 0,
          height: Number(screen.height) || 0,
          dpr: Number(window.devicePixelRatio) || 1,
        },
        webgl_vendor: webglVendor,
        webgl_renderer: webglRenderer,
        webgl_state: webglState,
      },
    };
  }

  try {
    let tz = "";
    let intlLocale = "";
    let numberLocale = "";
    try { tz = Intl.DateTimeFormat().resolvedOptions().timeZone || ""; } catch (_e) {}
    try { intlLocale = Intl.DateTimeFormat().resolvedOptions().locale || ""; } catch (_e) {}
    try { numberLocale = Intl.NumberFormat().resolvedOptions().locale || ""; } catch (_e) {}
    const langs = Array.from(
      navigator.languages && navigator.languages.length
        ? navigator.languages
        : (navigator.language ? [navigator.language] : [])
    );
    const fontData = probeFonts();
    const [webrtc, envDev] = await Promise.all([probeWebrtc(), probeEnvAndDevice()]);
    const payload = {
      timezone: tz,
      timezoneOffset: new Date().getTimezoneOffset(),
      language: String(navigator.language || ""),
      languages: langs,
      intlLocale,
      numberLocale,
      canvasAvailable: fontData.canvasAvailable,
      scFonts: fontData.scFonts,
      tcFonts: fontData.tcFonts,
      vendorFonts: fontData.vendorFonts,
      webrtc,
      ...envDev,
    };
    async function report(id) {
      const resp = await fetch("/report/" + id, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
      });
      if (!resp.ok) throw new Error("HTTP " + resp.status);
      return resp.json();
    }
    const {retry} = await report(pathId);
    if (mode === "stun" && retry) {
      statusEl.textContent = "首轮 UDP 计数受干扰，正在重新采样 WebRTC…";
      payload.webrtc = await probeWebrtc();
      await report(retry);
    }
    statusEl.textContent = "客机 Firefox 环境采样已完成，可以关闭此标签页。";
  } catch (err) {
    statusEl.textContent = "客机 Firefox 环境采样失败：" + (err && err.message ? err.message : "unknown");
  }
})();
</script>
</body>
</html>
"""

state_lock = threading.Lock()
retry_path_id = secrets.token_hex(24)
state = {"report": None, "payload": None}
done_event = threading.Event()
server_port = 0

ALLOWED_SC_FONTS = frozenset(json.loads(FONTS_SC_JS))
ALLOWED_TC_FONTS = frozenset(json.loads(FONTS_TC_JS))
ALLOWED_VF_FONTS = frozenset(json.loads(FONTS_CN_VENDOR_JS))
ALLOWED_WEBRTC_LABELS = frozenset(("mdns", "private_ip", "public_ip"))


def _clean_str(val, max_len):
    if not isinstance(val, str):
        return ""
    return "".join(ch for ch in val if ch.isprintable())[:max_len]


def _clean_str_list(val, max_items, max_len):
    if not isinstance(val, list):
        return []
    return [_clean_str(x, max_len) for x in val[:max_items] if isinstance(x, str)]


def _clean_font_list(val, allowed):
    if not isinstance(val, list):
        return None
    out = []
    seen = set()
    for item in val:
        if isinstance(item, str) and item in allowed and item not in seen:
            seen.add(item)
            out.append(item)
            if len(out) >= len(allowed):
                break
    return out


def sanitize_observed(data):
    out = {}
    if isinstance(data.get("timezone"), str):
        out["timezone"] = _clean_str(data.get("timezone"), 100)
    raw_off = data.get("timezoneOffset")
    if isinstance(raw_off, int) and not isinstance(raw_off, bool) and -900 <= raw_off <= 900:
        out["timezoneOffset"] = raw_off
    if isinstance(data.get("language"), str):
        out["language"] = _clean_str(data.get("language"), 64)
    if isinstance(data.get("languages"), list):
        out["languages"] = _clean_str_list(data.get("languages"), 16, 64)
    if isinstance(data.get("intlLocale"), str):
        out["intlLocale"] = _clean_str(data.get("intlLocale"), 64)
    if isinstance(data.get("numberLocale"), str):
        out["numberLocale"] = _clean_str(data.get("numberLocale"), 64)
    if isinstance(data.get("canvasAvailable"), bool):
        out["canvasAvailable"] = data.get("canvasAvailable")
    sc_f = _clean_font_list(data.get("scFonts"), ALLOWED_SC_FONTS)
    if sc_f is not None:
        out["scFonts"] = sc_f
    tc_f = _clean_font_list(data.get("tcFonts"), ALLOWED_TC_FONTS)
    if tc_f is not None:
        out["tcFonts"] = tc_f
    vf_f = _clean_font_list(data.get("vendorFonts"), ALLOWED_VF_FONTS)
    if vf_f is not None:
        out["vendorFonts"] = vf_f
    if isinstance(data.get("userAgent"), str):
        out["userAgent"] = _clean_str(data.get("userAgent"), 512)
    if isinstance(data.get("platform"), str):
        out["platform"] = _clean_str(data.get("platform"), 128)
    if isinstance(data.get("brands"), list):
        out["brands"] = _clean_str_list(data.get("brands"), 16, 128)
    if isinstance(data.get("highModel"), str):
        out["highModel"] = _clean_str(data.get("highModel"), 128)
    if isinstance(data.get("highPlatform"), str):
        out["highPlatform"] = _clean_str(data.get("highPlatform"), 128)

    raw_w = data.get("webrtc")
    if isinstance(raw_w, dict):
        w_state = raw_w.get("state")
        if w_state not in ("ok", "api_unavailable", "error"):
            w_state = "error"
        raw_cnt = raw_w.get("ip_count")
        ip_cnt = raw_cnt if isinstance(raw_cnt, int) and not isinstance(raw_cnt, bool) and 0 <= raw_cnt <= 256 else 0
        raw_lbls = raw_w.get("labels")
        lbls = []
        if isinstance(raw_lbls, list):
            for lb in raw_lbls:
                if isinstance(lb, str) and lb in ALLOWED_WEBRTC_LABELS and lb not in lbls:
                    lbls.append(lb)
                    if len(lbls) >= 4:
                        break
        raw_err = raw_w.get("error")
        gathering = raw_w.get("gathering_state")
        if (type(raw_cnt) is not int or raw_cnt != ip_cnt or not isinstance(raw_lbls, list)
                or raw_lbls != lbls or "error" not in raw_w
                or any(type(raw_w.get(k)) is not bool for k in ("has_mdns", "has_host_ip", "has_srflx_ip", "timed_out"))):
            w_state = "error"
        out["webrtc"] = {
            "state": w_state,
            "has_mdns": raw_w.get("has_mdns") is True,
            "has_host_ip": raw_w.get("has_host_ip") is True,
            "has_srflx_ip": raw_w.get("has_srflx_ip") is True,
            "ip_count": ip_cnt,
            "labels": lbls,
            "gathering_state": gathering if gathering in ("new", "gathering", "complete") else "unknown",
            "timed_out": raw_w.get("timed_out") is True,
            "error": None if "error" in raw_w and raw_err is None else "probe_error",
        }

    raw_ep = data.get("env_probe")
    if isinstance(raw_ep, dict):
        np_val = raw_ep.get("notificationPermission")
        ps_val = raw_ep.get("permissionsState")
        out["env_probe"] = {
            "webdriver": raw_ep.get("webdriver") is True,
            "userAgent": _clean_str(raw_ep.get("userAgent"), 512),
            "brands": _clean_str_list(raw_ep.get("brands"), 16, 128),
            "blink": raw_ep.get("blink") is True,
            "mobile": raw_ep.get("mobile") is True,
            "hasChromeObject": raw_ep.get("hasChromeObject") is True,
            "notificationPermission": _clean_str(np_val, 32) if isinstance(np_val, str) else None,
            "permissionsState": _clean_str(ps_val, 32) if isinstance(ps_val, str) else None,
        }

    raw_dev = data.get("device")
    if isinstance(raw_dev, dict):
        raw_scr = raw_dev.get("screen") if isinstance(raw_dev.get("screen"), dict) else {}
        sw = raw_scr.get("width")
        sh = raw_scr.get("height")
        sd = raw_scr.get("dpr")
        sw_ok = sw if isinstance(sw, int) and not isinstance(sw, bool) and 0 <= sw <= 32768 else 0
        sh_ok = sh if isinstance(sh, int) and not isinstance(sh, bool) and 0 <= sh <= 32768 else 0
        sd_ok = sd if isinstance(sd, (int, float)) and not isinstance(sd, bool) and 0 <= sd <= 16 else 1
        wg_state = raw_dev.get("webgl_state")
        out["device"] = {
            "platform": _clean_str(raw_dev.get("platform"), 128),
            "screen": {"width": sw_ok, "height": sh_ok, "dpr": sd_ok},
            "webgl_vendor": _clean_str(raw_dev.get("webgl_vendor"), 256),
            "webgl_renderer": _clean_str(raw_dev.get("webgl_renderer"), 256),
            "webgl_state": wg_state if wg_state in ("observed", "unavailable") else "unavailable",
        }
    return out

html_bytes = (
    HTML_TEMPLATE
    .replace("__CSP_NONCE__", csp_nonce)
    .replace("__PATH_ID_JSON__", json.dumps(secret_path_id))
    .replace("__MODE_JSON__", json.dumps(mode))
    .replace("__FONTS_SC__", FONTS_SC_JS)
    .replace("__FONTS_TC__", FONTS_TC_JS)
    .replace("__FONTS_CN_VENDOR__", FONTS_CN_VENDOR_JS)
    .encode("utf-8")
)

def mark_window(event):
    if mode == "stun" and sys.argv[-1] == "monitor":
        print(event, flush=True)
        return sys.stdin.readline().strip()

def retryable(w):
    # sanitize_observed rejects malformed fields before this one-use handoff.
    return (w and w["state"] == "ok" and w["timed_out"] and w["gathering_state"] == "gathering"
            and w["error"] is None and w["ip_count"] == 0 and not w["has_host_ip"]
            and not w["has_srflx_ip"] and w["labels"] == (["mdns"] if w["has_mdns"] else []))

class AuditHandler(BaseHTTPRequestHandler):
    def setup(self):
        self.request.settimeout(5)
        super().setup()

    def log_message(self, *_args):
        pass

    def _send(self, code, ctype, data):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header(
            "Content-Security-Policy",
            f"default-src 'none'; script-src 'nonce-{csp_nonce}'; style-src 'nonce-{csp_nonce}'; "
            "connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'",
        )
        self.end_headers()
        self.wfile.write(data)

    def _send_json(self, code, obj):
        self._send(code, "application/json; charset=utf-8", json.dumps(obj).encode("utf-8"))

    def do_GET(self):
        expected_host = f"127.0.0.1:{server_port}"
        if self.headers.get_all("Host") != [expected_host]:
            self._send_json(403, {"error": "forbidden"})
            return
        if self.path == f"/check/{secret_path_id}":
            with state_lock:
                if state.get("opened"):
                    self._send_json(410, {"error": "already_opened"})
                    return
                state["opened"] = True
            if mode == "stun" and mark_window("begin") != "allow":
                done_event.set()
                self._send_json(409, {"error": "isolation_unverified"})
                return
            with state_lock:
                state["report"] = secret_path_id
            self._send(200, "text/html; charset=utf-8", html_bytes)
        else:
            self._send_json(404, {"error": "not_found"})

    def do_POST(self):
        expected_host = f"127.0.0.1:{server_port}"
        expected_origin = f"http://{expected_host}"
        if self.headers.get_all("Host") != [expected_host]:
            self._send_json(403, {"error": "forbidden"})
            return
        origins = self.headers.get_all("Origin")
        if origins != [expected_origin]:
            self._send_json(403, {"error": "forbidden"})
            return
        if self.path not in (f"/report/{secret_path_id}", f"/report/{retry_path_id}"):
            self._send_json(404, {"error": "not_found"})
            return
        if self.headers.get("Transfer-Encoding"):
            self._send_json(400, {"error": "invalid_request"})
            return
        cls = self.headers.get_all("Content-Length")
        if not cls or len(cls) != 1 or not cls[0].isdigit():
            self._send_json(400, {"error": "invalid_length"})
            return
        length = int(cls[0])
        if length > 16384:
            self._send_json(413, {"error": "payload_too_large"})
            return
        raw = self.rfile.read(length)
        if len(raw) != length:
            self._send_json(400, {"error": "incomplete_body"})
            return
        try:
            data = json.loads(raw.decode("utf-8"))
        except Exception:
            self._send_json(400, {"error": "invalid_json"})
            return
        if not isinstance(data, dict):
            self._send_json(400, {"error": "invalid_json"})
            return
        sanitized = sanitize_observed(data)
        with state_lock:
            if not state["report"] or self.path != f"/report/{state['report']}":
                self._send_json(410, {"error": "already_consumed"})
                return
            first = state["report"] == secret_path_id
            state["report"] = None
            state["payload"] = sanitized
        eligible = first and mode == "stun" and retryable(sanitized.get("webrtc"))
        if mark_window("eligible" if eligible else "end") == "retry" and eligible:
            with state_lock:
                state["report"] = retry_path_id
            self._send_json(200, {"retry": retry_path_id})
            return
        done_event.set()
        self._send_json(200, {"ok": True})

server = ThreadingHTTPServer(("127.0.0.1", 0), AuditHandler)
server.daemon_threads = True
server_port = server.server_port
srv_thread = threading.Thread(target=server.serve_forever, daemon=True)
srv_thread.start()

def sample():
    check_url = f"http://127.0.0.1:{server_port}/check/{secret_path_id}"
    launch_mode = "start-if-needed" if sys.argv[2:3] == ["start-if-needed"] else "existing-only"
    opening = "18" if mode == "stun" and launch_mode == "existing-only" else "45"
    open_timeout = float(os.environ.get("SANDBOX_AUDIT_OPEN_TIMEOUT", opening))
    # Two ICE deadlines plus controls, leaving time for the 5 s ID check before the 30 s lease.
    wait_timeout = float(os.environ.get("SANDBOX_AUDIT_WAIT_TIMEOUT", "22" if mode == "stun" else "15"))
    with subprocess.Popen([str(session_script), "audit-open", check_url, launch_mode],
                          stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True) as browser:
        try:
            if not select.select([browser.stdout], [], [], open_timeout)[0]:
                return {"status": "error", "reason": "timeout"}
            reply = browser.stdout.readline().strip()
            if reply == "inactive":
                return {"status": "not_run", "reason": "browser_not_running"}
            if reply == "busy":
                return {"status": "error", "reason": "busy"}
            kind, _, inv_before = reply.partition(" ")
            if kind not in ("existing", "temporary") or not inv_re.fullmatch(inv_before):
                return {"status": "error", "reason": "browser_open_failed"}
            if not done_event.wait(timeout=wait_timeout):
                return {"status": "error", "reason": "timeout"}
            if state["payload"] is None:
                return {"status": "error", "reason": "isolation_unverified"}
            if get_invocation_id() != inv_before:
                return {"status": "error", "reason": "session_changed"}
            with state_lock:
                return {"status": "ok", "mode": mode, "invocation_id": inv_before,
                        "temporary_session": kind == "temporary", "observed": state["payload"]}
        finally:
            browser.stdin.close()
            # EOF releases an owned Firefox before the result reaches the panel.
            if browser.wait() != 0:
                raise RuntimeError("browser_session_failed")

try:
    try:
        result = sample()
    except (OSError, RuntimeError):
        result = {"status": "error", "reason": "browser_session_failed"}
    print(json.dumps(result))
finally:
    server.shutdown()
    server.server_close()
'''


# The SSH login may inspect nft. Keep the collector and Firefox under the unprivileged guest user.
GUEST_MONITOR_SOURCE = r'''
import json, pwd, re, select, subprocess, sys, time
from pathlib import Path

def snapshot(port):
    try:
        uid = pwd.getpwnam("mihomo").pw_uid
        net = pwd.getpwnam("systemd-network").pw_uid
        disk = Path("/etc/nftables.conf").read_text()
        live = subprocess.run(["sudo", "-n", "nft", "list", "table", "inet", "claude_egress"],
                              capture_output=True, text=True, timeout=1, check=True).stdout
        def rules(text):
            text = text.replace('"mihomo"', str(uid)).replace('"systemd-network"', str(net))
            text = re.sub(r"counter packets [0-9]+ bytes [0-9]+", "counter", text)
            return [" ".join(line.split()) for line in text.splitlines() if line.strip()]
        table = rules(live)
        saved = rules(disk)
        drop = re.findall(r'^\s*oifname "tun0" meta l4proto udp counter packets ([0-9]+) bytes ([0-9]+) drop\s*$', live, re.M)
        phy = re.search(r'oifname "([a-zA-Z0-9_.-]+)" ct direction reply', live)
        if not phy or len(drop) != 1 or "table inet claude_egress {" not in saved or not port.isdigit():
            return "drift"
        interface = phy[1]
        expected = [
            "table inet claude_egress {", "chain output {",
            "type filter hook output priority filter; policy drop;",
            "meta nfproto ipv6 counter drop",
            f'oifname "lo" ip daddr 127.0.0.1 tcp dport {port} meta skuid != {uid} counter reject with tcp reset',
            'oifname "lo" accept',
            f"udp dport 53 meta skuid != {uid} counter drop",
            f"tcp dport 53 meta skuid != {uid} counter drop",
            'oifname "tun0" meta l4proto udp counter drop', 'oifname "tun0" counter accept',
            f'oifname "{interface}" ct direction reply ct state established,related counter accept',
            f'oifname "{interface}" ip daddr {{ 192.168.5.2, 255.255.255.255 }} udp sport 68 udp dport 67 meta skuid {net} counter accept',
            "counter drop", "}", "}"]
        if (table != expected or saved[saved.index(expected[0]):] != expected or interface in ("lo", "tun0")
                or any(Path(f"/proc/sys/net/ipv6/conf/{i}/disable_ipv6").read_text().strip() != "1"
                       for i in ("all", "default", "lo"))
                or re.findall(r"^\s*nameserver\s+(\S+)", Path("/etc/resolv.conf").read_text(), re.M) != ["127.0.0.1"]):
            return "drift"
        return table, Path("/sys/class/net/tun0/ifindex").read_text(), int(drop[0][0]), int(drop[0][1])
    except (KeyError, OSError, ValueError, subprocess.SubprocessError):
        return "unavailable"

def udp_detail(samples, started):
    hits = []
    mixed = control = invalid = active = False
    for (previous, a), (stamp, b) in zip(samples, samples[1:]):
        if "drift" in (a, b):
            return "drift"
        if "unavailable" in (a, b):
            return "unavailable"
        packets, size = b[2] - a[2], b[3] - a[3]
        if a[:2] != b[:2] or packets < 0 or size < 0 or (packets == 0) != (size == 0):
            return "drift"
        # Use only whole short windows consistent with 48-byte IPv4 STUN requests.
        if not packets:
            continue
        if stamp <= started:
            control |= size == 48 * packets
            continue
        active = True
        if stamp - previous > 0.25 or stamp - started > 6.2:
            invalid |= size == 48 * packets
        elif size == 48 * packets:
            hits.append((stamp, packets))
        elif packets > 1:
            mixed = True

    if invalid:
        return "timing_invalid"
    if control:
        return "control_activity"
    if len(hits) >= 4 and matches_retries(hits):
        return "stun_retry_pattern"
    # Only request a fresh measurement. Never credit a mixed window as a STUN packet.
    pairs = [stamp for stamp, n in hits if n == 2]
    if (mixed and 3 <= len(pairs) <= 6 and pairs[-1] - pairs[0] <= 3.1 + 0.18
            and any(abs(b - a - gap) <= 0.18 for a in pairs for b in pairs for gap in (0.8, 1.6, 2.4, 3.1))):
        return "mixed_retries"
    return "insufficient_pattern" if active else "no_drops"

def matches_retries(hits):
    # Firefox retries after doubling delays (0.1, 0.2, 0.4, 0.8, 1.6 s).
    # Anchor at the final pair. Allow one polling interval plus jitter, grouping the first 0.3 s.
    tolerance = 0.18
    origin = hits[-1][0] - 3.1
    early = middle = later = last = 0
    for stamp, packets in hits:
        offset = stamp - origin
        if -tolerance <= offset <= 0.3 + tolerance:
            early += packets
        elif abs(offset - 0.7) <= tolerance:
            middle += packets
        elif abs(offset - 1.5) <= tolerance:
            later += packets
        elif abs(offset - 3.1) <= tolerance:
            last += packets
        else:
            return False
    # Background bursts can straddle windows. Require eight of the expected twelve packets.
    return (1 <= early <= 6 and middle <= 2 and later <= 2 and last == 2
            and early + middle + later + last >= 8
            and sum(n >= 2 for n in (early, middle, later)) >= 2)

def evidence(detail):
    return detail if detail in ("drift", "unavailable", "stun_retry_pattern") else "inconclusive"

user, port, *args = sys.argv[1:]
cmd = ["sudo", "-n", "-u", user, "-H", "--", "/usr/bin/python3", "-I", "-c",
       "import json,sys;exec(json.loads(sys.stdin.readline()))", "stun", *args, "monitor"]
with subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True) as child:
    print(json.dumps(collector), file=child.stdin, flush=True)
    details = []
    line = child.stdout.readline()
    if line == "begin\n":
        time.sleep(1.6)  # Let Firefox startup traffic subside before the control windows.
        samples = []
        def record():
            current = snapshot(port)
            samples.append((time.monotonic(), current))
            return not isinstance(current, str)

        for attempt in range(2):
            for i in range(4):
                if i:
                    time.sleep(0.10)
                if not record():
                    break
            started = time.monotonic()
            # A single failed snapshot has no pair for udp_detail to inspect.
            control = samples[-1][1] if len(samples) == 1 else udp_detail(samples, started)
            if control in ("drift", "unavailable", "control_activity"):
                details = [control]
                print("blocked", file=child.stdin, flush=True)
                line = child.stdout.readline()
                break
            print("retry" if attempt else "allow", file=child.stdin, flush=True)
            for _ in range(60):
                if isinstance(samples[-1][1], str) or time.monotonic() - started >= 6:
                    break
                if select.select([child.stdout], [], [], 0.10)[0]:
                    break
                record()
            line = child.stdout.readline()
            if line not in ("eligible\n", "end\n"):
                break
            elapsed = time.monotonic() - started
            record()
            detail = udp_detail(samples, started)
            if detail in ("stun_retry_pattern", "mixed_retries") and not 6 <= elapsed <= 15:
                detail = "timing_invalid"
            details.append(detail)
            if not attempt and line == "eligible\n" and detail == "mixed_retries":
                samples = samples[-1:]
                continue
            print(file=child.stdin, flush=True)
            line = child.stdout.readline()
            break
    payload = json.loads(line)
    if child.wait() != 0:
        sys.exit(1)
    payload["udp_details"] = details
    payload["udp_evidence"] = evidence(details[-1]) if details else "unavailable"
    print(json.dumps(payload))
'''


def js_round(val):
    return int(math.floor(val + 0.5))


def score_timezone_cn(tz):
    if tz in CN_TIMEZONES:
        return 1.0
    if tz in GREATER_CN_TIMEZONES:
        return 0.6
    return 0.0


def score_languages_cn(langs):
    lst = [str(item or "").lower() for item in langs if str(item or "").strip()]
    is_tw = lambda l: l.startswith("zh-tw") or ("hant" in l and "tw" in l)
    is_hkmo = lambda l: l.startswith("zh-hk") or l.startswith("zh-mo")
    is_trad = lambda l: is_tw(l) or is_hkmo(l) or "hant" in l
    first_trad = next((i for i, l in enumerate(lst) if is_trad(l)), -1)
    is_hans_cn = lambda l, i: (
        l.startswith("zh-cn") or "hans" in l or (l == "zh" and (first_trad == -1 or i < first_trad))
    )
    kept = [(l, i) for i, l in enumerate(lst) if not is_tw(l) and not (l == "zh" and first_trad != -1 and i > first_trad)]
    if not kept:
        return 0.0
    primary_l, primary_i = kept[0]
    if is_hans_cn(primary_l, primary_i):
        return 1.0
    if is_hkmo(primary_l) or "hant" in primary_l:
        return 0.5
    if any(is_hans_cn(l, i) for l, i in kept):
        return 0.7
    if any(l.startswith("zh") for l, _ in kept):
        return 0.4
    return 0.0


def score_intl_locale_cn(locale_str):
    low = locale_str.lower()
    if low.startswith("zh-cn") or "hans" in low or low == "zh":
        return 1.0
    if low.startswith("zh") and not low.startswith("zh-tw"):
        return 0.5
    return 0.0


def score_timezone_offset_cn(offset_west_minutes):
    return 0.7 if offset_west_minutes == -480 else 0.0


def score_browser_cn(probe):
    for pat, name in CN_BROWSER_PATTERNS:
        if pat.search(probe):
            return name, 1.0
    return None, 0.0


def score_device_cn(probe):
    for pat, name, score in CN_DEVICE_PATTERNS:
        if pat.search(probe):
            return name, score
    return None, 0.0


def score_emoji_vendor(probe):
    p = probe.lower()
    if re.search(r"iphone|ipad|ipod|mac", p):
        vendor = "Apple"
    elif "android" in p or "cros" in p:
        vendor = "Google"
    elif "win" in p:
        vendor = "Microsoft"
    elif "linux" in p:
        vendor = "Linux / Other"
    else:
        vendor = "Unknown"
    scores = {
        "Apple": 0.25,
        "Microsoft": 0.4,
        "Google": 0.35,
        "Linux / Other": 0.5,
        "Unknown": 0.4,
    }
    return vendor, scores[vendor]


def signal_verdict(score):
    if score >= 0.6:
        return "high"
    if score >= 0.25:
        return "medium"
    return "low"


def risk_band(total):
    if total <= 30:
        return "low"
    if total <= 60:
        return "medium"
    return "high"


def format_utc_offset(offset_west_minutes):
    utc_hours = -offset_west_minutes / 60.0
    sign = "+" if utc_hours >= 0 else "-"
    abs_hours = abs(utc_hours)
    if abs_hours == int(abs_hours):
        return f"UTC{sign}{int(abs_hours)}"
    return f"UTC{sign}{abs_hours:g}"


def decide_env_checks(env_probe):
    if not isinstance(env_probe, dict):
        env_probe = {}
    webdriver = env_probe.get("webdriver") is True
    ua = env_probe.get("userAgent") if isinstance(env_probe.get("userAgent"), str) else ""
    raw_brands = env_probe.get("brands")
    brands = [str(b) for b in raw_brands] if isinstance(raw_brands, list) else []
    blink = env_probe.get("blink") is True
    mobile = env_probe.get("mobile") is True
    has_chrome = env_probe.get("hasChromeObject") is True
    notif_perm = env_probe.get("notificationPermission")
    perm_state = env_probe.get("permissionsState")

    is_desktop_chrome = blink and (not mobile) and any(b == "Google Chrome" for b in brands)

    results = []
    for cid in ("webdriver", "headless-ua", "chrome-object", "notification-permission"):
        if cid == "webdriver":
            status = "hit" if webdriver else "clear"
        elif cid == "headless-ua":
            if "HeadlessChrome" in ua or any("HeadlessChrome" in b for b in brands):
                status = "hit"
            else:
                status = "clear"
        elif cid == "chrome-object":
            if not is_desktop_chrome:
                status = "na"
            else:
                status = "clear" if has_chrome else "hit"
        else:
            if not blink or perm_state is None or notif_perm is None:
                status = "na"
            elif perm_state == "prompt" and notif_perm == "denied":
                status = "hit"
            else:
                status = "clear"
        verdict = "high" if status == "hit" else ("na" if status == "na" else "low")
        results.append({"id": cid, "status": status, "verdict": verdict})
    return results


def classify_renderer(renderer):
    if not renderer or renderer in ("WebKit WebGL", "WebGL"):
        return "unobserved"
    if SOFTWARE_RENDERER_RE.search(renderer):
        return "software"
    if VIRTUAL_RENDERER_RE.search(renderer):
        return "virtual-gpu"
    return "driver-reported"


def zone_matches_expected(detected_tz, expected_tz):
    if not detected_tz or not expected_tz:
        return None
    if detected_tz == expected_tz:
        return True
    try:
        z1 = ZoneInfo(detected_tz)
        z2 = ZoneInfo(expected_tz)
        p1 = os.path.realpath(f"/usr/share/zoneinfo/{z1.key}")
        p2 = os.path.realpath(f"/usr/share/zoneinfo/{z2.key}")
        return p1 == p2
    except Exception:
        return False


def assess_webrtc(w, mode, udp):
    if not isinstance(w, dict):
        return "invalid_sample", "unknown", None, "none"
    count = w.get("ip_count")
    labels = w.get("labels")
    scopes = [k for k in ("private_ip", "public_ip") if isinstance(labels, list) and k in labels]
    exposed = (scopes or w.get("has_host_ip") is True or w.get("has_srflx_ip") is True
               or (type(count) is int and count > 0))
    scope = "unspecified" if exposed else "none"
    if scopes:
        scope = "both" if len(scopes) == 2 else scopes[0]
    valid = (w.get("state") == "ok" and type(count) is int and 0 <= count <= 256
             and isinstance(labels, list) and all(isinstance(v, str) and v in ALLOWED_WEBRTC_LABELS for v in labels)
             and len(set(labels)) == len(labels) and w.get("has_mdns") is ("mdns" in labels)
             and all(type(w.get(k)) is bool for k in ("has_host_ip", "has_srflx_ip", "timed_out"))
             and "error" in w and w["error"] is None)
    complete = valid and w["timed_out"] is False and w.get("gathering_state") == "complete"
    if exposed:
        if mode == "local":
            return "local_only_ip", "local_only", None, scope
        if complete:
            return "ip_exposed", "measured", 0.5, scope
        return "ip_exposed_incomplete", "unknown", None, scope
    if w.get("state") in ("api_unavailable", "error"):
        return w["state"], "unknown", None, scope
    if not valid:
        return "probe_error" if w.get("error") is not None else "invalid_sample", "unknown", None, scope
    if mode == "local":
        return "local_only_mdns" if w["has_mdns"] else "local_only_no_ip", "local_only", None, scope
    if udp == "drift":
        return "isolation_changed", "unknown", None, scope
    if complete:
        return "complete_mdns_only" if w["has_mdns"] else "complete_no_ip", "measured", 0.0, scope
    if w["timed_out"] and w.get("gathering_state") == "gathering":
        return "isolated" if udp == "stun_retry_pattern" else "stun_timeout_no_ip", "unknown", None, scope
    return "setup_failed", "unknown", None, scope


def score_observation(observed, mode, expected_tz="", invocation_id=None, udp_evidence=None):
    if not isinstance(observed, dict):
        return {
            "status": "error",
            "reason": "invalid_response",
            "mode": mode,
            "invocation_id": invocation_id,
            "score": None,
            "band": None,
            "coverage": {"measured": 0, "total": 10, "complete": False, "note": "invalid_response"},
            "expected_tz": expected_tz,
            "detected_tz": None,
            "tz_matches_expected": None,
            "webrtc_state": None,
            "signals": [],
            "env_checks": [],
            "device": None,
        }

    tz_val = observed.get("timezone")
    tz_ok = isinstance(tz_val, str) and bool(tz_val.strip())
    tz_clean = tz_val.strip() if tz_ok else ""

    raw_langs = observed.get("languages")
    raw_lang = observed.get("language")
    langs = []
    if isinstance(raw_langs, list):
        langs = [str(x).strip() for x in raw_langs if isinstance(x, str) and x.strip()]
    if not langs and isinstance(raw_lang, str) and raw_lang.strip():
        langs = [raw_lang.strip()]
    langs_ok = bool(langs)

    canvas_ok = observed.get("canvasAvailable") is True
    raw_sc = observed.get("scFonts")
    raw_tc = observed.get("tcFonts")
    raw_vf = observed.get("vendorFonts")
    fonts_ok = canvas_ok and isinstance(raw_sc, list) and isinstance(raw_tc, list)
    vfonts_ok = canvas_ok and isinstance(raw_vf, list)
    sc_set = set(FONTS_SC)
    tc_set = set(FONTS_TC)
    vf_set = set(FONTS_CN_VENDOR)
    sc_hits = [f for f in FONTS_SC if f in (raw_sc or []) and f in sc_set]
    tc_hits = [f for f in FONTS_TC if f in (raw_tc or []) and f in tc_set]
    vf_hits = [f for f in FONTS_CN_VENDOR if f in (raw_vf or []) and f in vf_set]

    ua = observed.get("userAgent")
    ua_ok = isinstance(ua, str) and bool(ua)
    plat = observed.get("platform")
    plat_ok = isinstance(plat, str)
    raw_brands = observed.get("brands")
    brands = [str(b) for b in raw_brands if isinstance(b, str)] if isinstance(raw_brands, list) else []
    high_model = str(observed.get("highModel") or "")
    high_platform = str(observed.get("highPlatform") or "")

    intl_locale = observed.get("intlLocale")
    intl_ok = isinstance(intl_locale, str) and bool(intl_locale.strip())

    tz_off = observed.get("timezoneOffset")
    tz_off_ok = isinstance(tz_off, int) and not isinstance(tz_off, bool) and (-900 <= tz_off <= 900)

    if udp_evidence not in ("drift", "stun_retry_pattern", "inconclusive", "unavailable"):
        udp_evidence = "unavailable" if udp_evidence is None else "drift"
    webrtc_state, webrtc_status, webrtc_score, scope = assess_webrtc(observed.get("webrtc"), mode, udp_evidence)
    webrtc_raw = webrtc_state if scope == "none" else f"{webrtc_state} ({scope})"

    signals = []
    for sig_id, weight, claude_used, label_zh in WEIGHTS_CN:
        st = "unknown"
        raw = "unavailable"
        sc = None
        is_measured = False

        if sig_id == "timezone":
            if tz_ok:
                is_measured = True
                raw = tz_clean
                sc = score_timezone_cn(tz_clean)
        elif sig_id == "language":
            if langs_ok:
                is_measured = True
                raw = ", ".join(l.lower() for l in langs)
                sc = score_languages_cn(langs)
        elif sig_id == "fonts":
            if fonts_ok:
                is_measured = True
                hit = sc_hits + tc_hits
                if sc_hits:
                    sc = min(1.0, 0.75 + 0.08 * len(sc_hits))
                elif tc_hits:
                    sc = 0.2
                else:
                    sc = 0.0
                raw = (", ".join(hit[:4]) + ("..." if len(hit) > 4 else "")) if hit else "none detected"
        elif sig_id == "vendorFonts":
            if vfonts_ok:
                is_measured = True
                sc = 1.0 if len(vf_hits) >= 2 else (0.8 if len(vf_hits) == 1 else 0.0)
                raw = (", ".join(vf_hits[:3]) + ("..." if len(vf_hits) > 3 else "")) if vf_hits else "none detected"
        elif sig_id == "webrtcLeak":
            if webrtc_status == "measured":
                is_measured = True
            else:
                st = webrtc_status
            raw = webrtc_raw
            sc = webrtc_score
        elif sig_id == "cnBrowser":
            if ua_ok:
                is_measured = True
                bname, sc = score_browser_cn(f"{ua} {' '.join(brands)}")
                raw = bname or "none detected"
        elif sig_id == "deviceVendor":
            if ua_ok:
                is_measured = True
                dname, sc = score_device_cn(f"{ua}{(' ' + high_model) if high_model else ''}{(' ' + high_platform) if high_platform else ''}")
                raw = dname or "none detected"
        elif sig_id == "intlLocale":
            if intl_ok:
                is_measured = True
                raw = intl_locale.strip()
                sc = score_intl_locale_cn(raw)
        elif sig_id == "timezoneOffset":
            if tz_off_ok:
                is_measured = True
                raw = format_utc_offset(tz_off)
                sc = score_timezone_offset_cn(tz_off)
        elif sig_id == "emoji":
            if ua_ok or (plat_ok and plat):
                is_measured = True
                vendor, sc = score_emoji_vendor(f"{plat or ''} {ua or ''}")
                raw = f"{vendor} style"

        if is_measured and sc is not None:
            contrib = js_round(sc * weight)
            verdict = signal_verdict(sc)
            hit = sc >= 0.25
            st = "hit" if hit else "clear"
        else:
            contrib = None
            verdict = st
            hit = False

        signals.append({
            "id": sig_id,
            "label_zh": label_zh,
            "weight": weight,
            "claude_used": claude_used,
            "status": st,
            "raw": raw,
            "score": sc,
            "contribution": contrib,
            "verdict": verdict,
            "hit": hit,
        })

    measured_count = sum(1 for s in signals if s["status"] in ("hit", "clear"))
    complete = (mode == "stun" and measured_count == 10)
    if complete:
        total = min(100, sum(s["contribution"] for s in signals))
        band = risk_band(total)
        coverage = {"measured": 10, "total": 10, "complete": True, "note": "complete"}
        reason = "measured"
    else:
        total = None
        band = None
        if mode == "local" and webrtc_status == "local_only" and measured_count == 9:
            note = "webrtc_local_only"
            reason = "local_only"
        else:
            note = "incomplete_signals"
            reason = "incomplete"
        coverage = {"measured": measured_count, "total": 10, "complete": False, "note": note}

    dev_in = observed.get("device") if isinstance(observed.get("device"), dict) else {}
    scr_in = dev_in.get("screen") if isinstance(dev_in.get("screen"), dict) else {}
    scr_w = scr_in.get("width") if isinstance(scr_in.get("width"), int) else 0
    scr_h = scr_in.get("height") if isinstance(scr_in.get("height"), int) else 0
    scr_dpr = scr_in.get("dpr") if isinstance(scr_in.get("dpr"), (int, float)) else 1
    renderer = str(dev_in.get("webgl_renderer") or "")[:256]
    device_out = {
        "platform": str(dev_in.get("platform") or plat or "")[:128],
        "screen": f"{scr_w}x{scr_h}" if (scr_w and scr_h) else "",
        "dpr": scr_dpr,
        "webgl_renderer": renderer,
        "renderer_class": classify_renderer(renderer),
    }

    return {
        "status": "ok",
        "reason": reason,
        "mode": mode,
        "invocation_id": invocation_id,
        "score": total,
        "band": band,
        "coverage": coverage,
        "expected_tz": expected_tz,
        "detected_tz": tz_clean or None,
        "tz_matches_expected": zone_matches_expected(tz_clean, expected_tz),
        "webrtc_state": webrtc_state,
        "webrtc_scope": scope,
        "udp_evidence": udp_evidence if mode == "stun" else None,
        "signals": signals,
        "env_checks": decide_env_checks(observed.get("env_probe")),
        "device": device_out,
    }


def load_env(state_dir):
    env_file = Path(state_dir) / "env.sh"
    if not env_file.is_file():
        raise RuntimeError(f"Missing required environment config: {env_file}")
    cmd = [
        "/usr/bin/env",
        "-i",
        f"HOME={os.environ.get('HOME', '')}",
        "/bin/sh",
        "-eu",
        "-c",
        '. "$1"; '
        'for v in ENV_NAME LIMA_BIN LIMA_HOME LIMA_INSTANCE SSH_HOST GUEST_USER EGRESS_TZ; do '
        '  eval "val=\\${$v:-}"; '
        '  [ -n "$val" ] || { printf "%s required in %s\\n" "$v" "$1" >&2; exit 1; }; '
        'done; '
        '/usr/bin/python3 -I -c "import json,sys; print(json.dumps(sys.argv[1:]))" '
        '"$ENV_NAME" "$LIMA_BIN" "$LIMA_HOME" "$LIMA_INSTANCE" "$SSH_HOST" "$GUEST_USER" "$EGRESS_TZ" "${VM_TUNNEL_PORT:-}"',
        "_",
        str(env_file),
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=10)
    if proc.returncode != 0:
        raise RuntimeError(proc.stderr.strip() or f"Failed loading {env_file}")
    vals = json.loads(proc.stdout)
    return {
        "ENV_NAME": vals[0],
        "LIMA_BIN": vals[1],
        "LIMA_HOME": vals[2],
        "LIMA_INSTANCE": vals[3],
        "SSH_HOST": vals[4],
        "GUEST_USER": vals[5],
        "EGRESS_TZ": vals[6],
        "VM_TUNNEL_PORT": vals[7],
    }


def make_not_run(reason, mode, expected_tz):
    return {
        "status": "not_run",
        "reason": reason,
        "mode": mode,
        "invocation_id": None,
        "score": None,
        "band": None,
        "coverage": {"measured": 0, "total": 10, "complete": False, "note": reason},
        "expected_tz": expected_tz,
        "detected_tz": None,
        "tz_matches_expected": None,
        "webrtc_state": None,
        "signals": [],
        "env_checks": [],
        "device": None,
    }


def run_audit(state_dir, mode, start_if_needed=False):
    cfg = load_env(state_dir)
    lima_env = {**os.environ, "LIMA_HOME": cfg["LIMA_HOME"]}
    try:
        vm_proc = subprocess.run(
            [cfg["LIMA_BIN"], "list", "--format", "{{.Status}}", cfg["LIMA_INSTANCE"]],
            capture_output=True, text=True, env=lima_env, timeout=10,
        )
        running = vm_proc.returncode == 0 and vm_proc.stdout.strip() == "Running"
    except (OSError, subprocess.SubprocessError):
        running = False

    if not running:
        return make_not_run("vm_not_running", mode, cfg["EGRESS_TZ"])

    ssh_cfg = Path(cfg["LIMA_HOME"]) / cfg["LIMA_INSTANCE"] / "ssh.config"
    ssh_cmd = [
        "/usr/bin/ssh",
        "-F", str(ssh_cfg),
        "-T",
        "-S", "none",
        "-o", "ControlMaster=no",
        "-o", "BatchMode=yes",
        "-o", "ConnectTimeout=5",
        "-o", "ServerAliveInterval=5",
        "-o", "ServerAliveCountMax=2",
        cfg["SSH_HOST"],
        f"sudo -n -u {shlex.quote(cfg['GUEST_USER'])} -H -- /usr/bin/python3 -I - {shlex.quote(mode)}",
    ]
    def collect(allow_launch):
        command = ssh_cmd.copy()
        source = GUEST_COLLECTOR_SOURCE
        if mode == "stun":
            command[-1] = shlex.join(["/usr/bin/python3", "-I", "-", cfg["GUEST_USER"], cfg["VM_TUNNEL_PORT"]])
            source = "collector = " + repr(source) + "\n" + GUEST_MONITOR_SOURCE
        if allow_launch:
            command.append("start-if-needed")
        timeout = 85 if allow_launch else 45
        if mode == "stun":
            timeout = 95 if allow_launch else 55
        try:
            proc = subprocess.run(command, input=source, capture_output=True, text=True,
                                  timeout=timeout, check=True)
            payload = json.loads(proc.stdout)
            if isinstance(payload, dict):
                return payload
        except subprocess.TimeoutExpired:
            return {"status": "error", "reason": "timeout"}
        except (OSError, subprocess.CalledProcessError):
            return {"status": "error", "reason": "ssh_failed"}
        except ValueError:
            pass
        return {"status": "error", "reason": "invalid_response"}

    raw_res = collect(False)
    if start_if_needed and raw_res.get("status") == "not_run" and raw_res.get("reason") == "browser_not_running":
        try:
            subprocess.run([str(state_dir / "open-claude-browser.sh"), "--egress"], capture_output=True,
                           timeout=35, check=True)
        except (OSError, subprocess.SubprocessError):
            raw_res = {"status": "error", "reason": "browser_egress_failed"}
        else:
            raw_res = collect(True)
    st = raw_res.get("status")
    if st == "not_run":
        reason = raw_res.get("reason") if isinstance(raw_res.get("reason"), str) else "browser_not_running"
        return make_not_run(reason, mode, cfg["EGRESS_TZ"])
    if st != "ok":
        reason = raw_res.get("reason") if isinstance(raw_res.get("reason"), str) else "probe_failed"
        return {**make_not_run(reason, mode, cfg["EGRESS_TZ"]), "status": "error"}

    result = score_observation(
        raw_res.get("observed"),
        mode=mode,
        expected_tz=cfg["EGRESS_TZ"],
        invocation_id=raw_res.get("invocation_id"),
        udp_evidence=raw_res.get("udp_evidence") if raw_res.get("mode") == mode else "drift",
    )
    result["temporary_session"] = raw_res.get("temporary_session") is True
    details = raw_res.get("udp_details")
    if (result["status"] == "ok" and mode == raw_res.get("mode") == "stun" and isinstance(details, list)
            and len(details) in (1, 2) and details[:-1] in ([], ["mixed_retries"])
            and details[-1] in ("stun_retry_pattern", "mixed_retries", "timing_invalid", "control_activity",
                                "no_drops", "insufficient_pattern", "drift", "unavailable")):
        attempts = []
        if len(details) == 2:
            attempts.append(dict(webrtc_state="stun_timeout_no_ip", udp_evidence="inconclusive", udp_detail=details[0]))
        attempts.append(dict(webrtc_state=result["webrtc_state"], udp_evidence=result["udp_evidence"], udp_detail=details[-1]))
        result["webrtc_attempts"] = attempts
    return result


def main():
    parser = argparse.ArgumentParser(description="Ephemeral guest Firefox fingerprint audit")
    parser.add_argument("state_dir", type=Path, nargs="?", help="deployed state directory containing env.sh")
    parser.add_argument("--mode", choices=("local", "stun"), default="local")
    parser.add_argument("--start-if-needed", action="store_true", help="temporarily start an idle guest Firefox")
    parser.add_argument("--score-stdin", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--expected-tz", default="", help=argparse.SUPPRESS)
    args = parser.parse_args()

    if args.score_stdin:
        observed = json.load(sys.stdin)
        print(json.dumps(score_observation(observed, mode=args.mode, expected_tz=args.expected_tz)))
        return 0

    if args.state_dir is None:
        parser.error("state_dir is required unless --score-stdin is passed")

    try:
        payload = run_audit(args.state_dir.resolve(), args.mode, args.start_if_needed)
    except RuntimeError as err:
        print(str(err), file=sys.stderr)
        return 1

    print(json.dumps(payload))
    return 0


if __name__ == "__main__":
    sys.exit(main())
