"""A separate short-lived origin. No console credentials or general-purpose navigation."""
from http.server import BaseHTTPRequestHandler, HTTPServer
import ctypes
import ipaddress
import json
import os
import re
import secrets
import struct
import subprocess
import time

from native import runtime

ICE = {
    'empty': ('observed', 'ICE 采集完成，零候选。未观察到 IP 暴露，不能证明 STUN 可达或 UDP 已阻断。'),
    'mdns': ('observed', 'ICE 采集完成，仅观察到 mDNS 名称，未观察到 IP 暴露。不能据此确认 STUN 可达。'),
    'placeholder': ('unknown', '仅见占位地址或 mDNS 名称，无法判断地址暴露情况。'),
    'invalid': ('unknown', '候选地址格式无效，无法判断地址暴露情况。'),
    'timeout': ('unknown', 'ICE 采集超时，结果不完整。请保持采样页打开并重测。'),
    'stun_error': ('unknown', 'STUN 返回错误，无法确认完整采集结果。请检查网络后重测。'),
    'init_error': ('unknown', 'WebRTC 初始化失败，请检查浏览器支持和策略后重测。'),
    'negotiation_error': ('unknown', 'WebRTC 协商失败或候选格式无效，请重新采样。'),
}

SCOPES = {'private4': '内网或非公网 IPv4', 'public4': '公网 IPv4',
          'private6': '内网或非公网 IPv6', 'public6': '公网 IPv6'}


def ice_result(value):
    if value in ICE:
        return ICE[value]
    parts = value.split('+')
    if parts == sorted(set(parts)) and all(part in SCOPES for part in parts):
        return 'fail', '候选或关联地址包含' + '、'.join(SCOPES[part] for part in parts) + '。不能判定为本机直连，请核对 Chrome 策略。'
    return None


SCRIPT = r"""
(async()=>{
  const key=location.hash.slice(1);
  history.replaceState(null,"","/");
  const post=async(path,data)=>{
    const response=await fetch(path,{method:"POST",credentials:"omit",redirect:"error",
      headers:{"X-Probe":key,"Content-Type":"application/json"},body:JSON.stringify(data)});
    if(!response.ok)throw Error();
  };
  const message=document.querySelector("p");
  try {
    await post("/begin",{});
    function classify(address){
      if(typeof address!=="string")return "invalid";
      if(/^(?:[a-z0-9_-]+\.)+local\.?$/i.test(address))return "mdns";
      if(/^(?:0|[1-9]\d{0,2})(?:\.(?:0|[1-9]\d{0,2})){3}$/.test(address)){
        const bytes=address.split(".").map(Number);
        if(bytes.some(x=>x>255))return "invalid";
        const [a,b,c]=bytes;
        if(address==="0.0.0.0")return "placeholder";
        return a===0||a===10||a===127||a>=224||a===169&&b===254||a===172&&b>=16&&b<=31||
          a===192&&(b===168||b===0&&(c===0||c===2))||a===100&&b>=64&&b<=127||
          a===198&&(b===18||b===19||b===51&&c===100)||a===203&&b===0&&c===113?"private4":"public4";
      }
      if(!address.includes(":")||!/^[a-f0-9:.]+$/i.test(address))return "invalid";
      try {
        const ip=new URL("http://["+address+"]/").hostname.slice(1,-1);
        if(ip==="::")return "placeholder";
        return /^[23][0-9a-f]{3}:/.test(ip)&&!/^2001:db8:/.test(ip)?"public6":"private6";
      }catch{return "invalid"}
    }
    async function sample(url){
      try{
        const res=await fetch(url,{cache:"no-store",credentials:"omit",redirect:"error",
          referrerPolicy:"no-referrer",signal:AbortSignal.timeout(12000)});
        if(res.status!==200||res.redirected)return "";
        const reader=res.body.getReader();
        let text="";
        for(;;){
          const {value,done}=await reader.read();
          if(done)return text.trim();
          if(text.length+value.length>128){void reader.cancel();return ""}
          text+=String.fromCharCode(...value);
        }
      }catch{return ""}
    }
    const ice=new Promise(resolve=>{
      let pc, failed=false, finished=false;
      const seen=new Set();
      const finish=state=>{
        if(finished)return;
        finished=true;
        const exposed=[...seen].filter(x=>/^(private|public)[46]$/.test(x)).sort();
        resolve(exposed.length?exposed.join("+"):failed?"stun_error":seen.has("invalid")?"invalid":state);
        pc?.close();
      };
      try {
        pc=new RTCPeerConnection({iceServers:[{urls:"stun:stun.l.google.com:19302"}]});
        pc.createDataChannel("test");
        const complete=()=>finish(seen.has("placeholder")?"placeholder":seen.has("mdns")?"mdns":"empty");
        pc.onicegatheringstatechange=()=>{
          if(pc.iceGatheringState==="complete")setTimeout(complete,0);
        };
        pc.onicecandidate=e=>{
          if(e.candidate===null)return complete();
          if(e.candidate?.candidate===""&&!e.candidate.address&&!e.candidate.relatedAddress)return;
          const c=e.candidate;
          const fields=typeof c?.candidate==="string"?c.candidate.trim().split(/\s+/):[];
          seen.add(classify(c?.address||fields[4]));
          if(fields.length)seen.add(classify(fields[4]));
          if(c?.relatedAddress)seen.add(classify(c.relatedAddress));
          for(let i=0;i<fields.length;i++)
            if(fields[i].toLowerCase()==="raddr")seen.add(classify(fields[i+1]));
        };
        pc.onicecandidateerror=()=>{failed=true};
        Promise.resolve().then(()=>pc.createOffer()).then(o=>pc.setLocalDescription(o))
          .catch(()=>finish("negotiation_error"));
        setTimeout(()=>finish("timeout"),10000);
      }catch{finish("init_error")}
    });
    const [v4,v6]=await Promise.all([sample("https://api.ipify.org"),sample("https://api6.ipify.org")]);
    const ip=/^(private|public)4$/.test(classify(v4))?v4:"";
    const ipv6=/^(private|public)6$/.test(classify(v6))?"reachable":"unknown";
    await post("/result",{ip,ipv6,ice:await ice});
    message.textContent="采样结束。请回到本机控制台查看结果，可关闭此页。";
  }catch{message.textContent="未能核对专用浏览器。请返回控制台重测。"}
})();
"""


def birth(pid):
    # Darwin PROC_PIDTBSDINFO includes the start time in microseconds, unlike ps lstart.
    info = ctypes.create_string_buffer(136)
    if ctypes.CDLL('/usr/lib/libproc.dylib').proc_pidinfo(pid, 3, 0, info, len(info)) != len(info):
        raise OSError
    seconds, micros = struct.unpack_from('=QQ', info, 120)
    if not seconds or micros >= 1000000:
        raise OSError
    return seconds, micros


def root(profile, port):
    roots = list(runtime.chrome_processes(runtime.user_processes('/bin/ps'), profile))
    if len(roots) != 1:
        return None
    pid = roots[0][0]
    stamp = birth(pid)
    if runtime.chrome_running('/bin/ps', profile, port) == 'matching' and birth(pid) == stamp:
        return pid, stamp
    return None


def peer(server, source):
    """Bind the actual loopback client socket to the selected Chrome process tree."""
    identity = root(server.profile, server.proxy)
    if not identity or (server.identity is not None and server.identity != identity):
        return False
    def collect(args):
        return subprocess.run(args, capture_output=True, check=True, text=True, timeout=4).stdout.splitlines()
    owners = set()
    pid = None
    for line in collect(['/usr/sbin/lsof','-nP','-Fpn','-a',f'-iTCP:{server.server_port}','-sTCP:ESTABLISHED']):
        if line.startswith('p') and line[1:].isdigit():
            pid = int(line[1:])
        if line == f'n127.0.0.1:{source}->127.0.0.1:{server.server_port}':
            owners.add(pid)
    if len(owners) != 1:
        return False
    parents = {}
    for line in collect(['/bin/ps','-x','-o','pid=','-o','ppid=']):
        fields = line.split()
        if len(fields) == 2 and all(f.isdigit() for f in fields):
            parents[int(fields[0])] = int(fields[1])
    pid = owners.pop()
    for _ in range(12):
        if pid == identity[0] and root(server.profile, server.proxy) == identity:
            server.identity = identity
            return True
        pid = parents.get(pid)
    return False


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *_):
        pass

    def setup(self):
        self.request.settimeout(3)
        super().setup()

    def answer(self, code, content=b''):
        self.send_response(code)
        self.send_header('Content-Type', 'text/html; charset=utf-8')
        self.send_header('Content-Security-Policy', f"default-src 'none'; script-src 'nonce-{self.server.nonce}'; "
                         "connect-src 'self' https://api.ipify.org https://api6.ipify.org; frame-ancestors 'none'; base-uri 'none'")
        self.send_header('Referrer-Policy','no-referrer')
        self.send_header('Cache-Control','no-store')
        self.send_header('Content-Length',str(len(content)))
        self.end_headers()
        self.wfile.write(content)

    def do_GET(self):
        if self.path != '/' or self.headers.get_all('Host') != [self.server.host]:
            return self.answer(404)
        self.answer(200, ('<!doctype html><html lang="zh-CN"><title>专用浏览器验收</title>'
                          '<p>正在核对专用 Chrome 与网络，请保持此页打开。</p>'
                          f'<script nonce="{self.server.nonce}">{SCRIPT}</script></html>').encode())

    def do_POST(self):
        s = self.server
        length = self.headers.get_all('Content-Length') or []
        if (self.headers.get_all('Host') != [s.host] or self.headers.get_all('Origin') != ['http://' + s.host]
                or self.headers.get_all('X-Probe') != [s.key] or self.headers.get_all('Content-Type') != ['application/json']
                or 'Transfer-Encoding' in self.headers or len(length) != 1 or not re.fullmatch('[0-9]{1,3}',length[0])
                or self.path != ('/result' if s.started else '/begin') or time.monotonic() >= s.deadline):
            return self.answer(403)
        try:
            data = json.loads(self.rfile.read(int(length[0])), object_pairs_hook=runtime.unique_object)
            if not peer(s, self.client_address[1]) or time.monotonic() >= s.deadline:
                return self.answer(403)
            if not s.started and data == {}:
                s.started = True
            elif (s.started and s.result is None and isinstance(data, dict) and set(data) == {'ice','ip','ipv6'}
                  and isinstance(data['ice'],str) and ice_result(data['ice']) and isinstance(data['ip'],str)
                  and data['ipv6'] in ('reachable', 'unknown')):
                s.result = (ipaddress.IPv4Address(data['ip']) if data['ip'] else None, data['ice'], data['ipv6'], s.identity)
            else:
                return self.answer(400)
        except (ValueError, OSError, subprocess.SubprocessError, runtime.SetupError):
            return self.answer(403)
        self.answer(200)


class Probe(HTTPServer):
    def handle_error(self, *_):
        pass


def measure(host, profile, port, guide=None):
    with Probe(('127.0.0.1',0), Handler) as server:
        server.profile, server.proxy = profile, port
        server.key, server.nonce = secrets.token_urlsafe(24), secrets.token_urlsafe(20)
        server.host = f'127.0.0.1:{server.server_port}'
        server.started, server.result = False, None
        server.timeout = 0.5
        server.deadline = time.monotonic() + 65
        url = f'http://{server.host}/#{server.key}'
        server.identity = root(profile, port)
        if host.kind == 'ny' and guide:
            if not server.identity:
                return None
            guide(url)
        elif host.kind == 'managed':
            if not server.identity and runtime.chrome_running('/bin/ps', profile, port) != 'stopped':
                return None
            subprocess.run([str(host.entry), 'chrome', 'open', url],
                           stdin=subprocess.DEVNULL, capture_output=True, timeout=40, check=True,
                           env={'HOME':str(os.path.expanduser('~')), 'PATH':'/usr/bin:/bin:/usr/sbin:/sbin'})
        else:
            return None
        while server.result is None and time.monotonic() < server.deadline:
            server.handle_request()
        return server.result
