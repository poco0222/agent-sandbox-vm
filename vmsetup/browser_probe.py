"""A separate short-lived origin. No console credentials or general-purpose navigation."""
from http.server import BaseHTTPRequestHandler, HTTPServer
import ipaddress
import json
import os
import re
import secrets
import subprocess
import time

from native import runtime

ICE = {
    'empty': ('observed', 'ICE 采集完成，零候选。未观察到 IP 暴露，不能证明 STUN 可达或 UDP 已阻断。'),
    'mdns': ('observed', 'ICE 采集完成，仅观察到 mDNS 名称，未观察到 IP 暴露。不能据此确认 STUN 可达。'),
    'exposed': ('fail', '观察到 IP 地址候选。请核对专用 Chrome 参数和 WebRTC 策略。'),
    'timeout': ('unknown', 'ICE 采集超时，结果不完整。请保持采样页打开并重测。'),
    'stun_error': ('unknown', 'STUN 返回错误，无法确认完整采集结果。请检查网络后重测。'),
    'init_error': ('unknown', 'WebRTC 初始化失败，请检查浏览器支持和策略后重测。'),
    'negotiation_error': ('unknown', 'WebRTC 协商失败或候选格式无效，请重新采样。'),
}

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
    const ice=new Promise(resolve=>{
      let pc, exposed=false, failed=false, observed=false, finished=false;
      const finish=state=>{
        if(finished)return;
        finished=true;
        resolve(exposed?"exposed":failed?"stun_error":state);
        pc?.close();
      };
      try {
        pc=new RTCPeerConnection({iceServers:[{urls:"stun:stun.l.google.com:19302"}]});
        pc.createDataChannel("test");
        const complete=()=>finish(observed?"mdns":"empty");
        pc.onicegatheringstatechange=()=>{
          if(pc.iceGatheringState==="complete")setTimeout(complete,0);
        };
        pc.onicecandidate=e=>{
          if(e.candidate===null)return complete();
          if(e.candidate?.candidate==="")return;
          const address=e.candidate?.address||e.candidate?.candidate?.split(" ")[4];
          if(!address)return finish("negotiation_error");
          if(address.endsWith(".local"))observed=true;
          else exposed=true;
        };
        pc.onicecandidateerror=()=>{failed=true};
        Promise.resolve().then(()=>pc.createOffer()).then(o=>pc.setLocalDescription(o))
          .catch(()=>finish("negotiation_error"));
        setTimeout(()=>finish("timeout"),10000);
      }catch{finish("init_error")}
    });
    let ip="";
    try {
      const res=await fetch("https://api.ipify.org",{cache:"no-store",credentials:"omit",
        redirect:"error",referrerPolicy:"no-referrer",signal:AbortSignal.timeout(12000)});
      const value=res.ok?(await res.text()).trim():"";
      if(/^\d{1,3}(\.\d{1,3}){3}$/.test(value))ip=value;
    }catch{}
    await post("/result",{ip,ice:await ice});
    message.textContent="采样结束。请回到本机控制台查看结果，可关闭此页。";
  }catch{message.textContent="未能核对专用浏览器。请返回控制台重测。"}
})();
"""


def peer(server, source):
    """Bind the actual loopback client socket to the selected Chrome process tree."""
    if runtime.chrome_running('/bin/ps', server.profile, server.proxy) != 'matching':
        return False
    roots = {pid for pid, _ in runtime.chrome_processes(runtime.user_processes('/bin/ps'), server.profile)}
    if len(roots) != 1 or roots != getattr(server,'roots',roots):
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
        if pid in roots:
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
                         "connect-src 'self' https://api.ipify.org; frame-ancestors 'none'; base-uri 'none'")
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
            data = json.loads(self.rfile.read(int(length[0])))
            if not peer(s, self.client_address[1]):
                return self.answer(403)
            if not s.started and data == {}:
                s.started = True
            elif (s.started and s.result is None and isinstance(data, dict) and set(data) == {'ice','ip'}
                  and isinstance(data['ice'],str) and data['ice'] in ICE and isinstance(data['ip'],str)):
                s.result = (ipaddress.IPv4Address(data['ip']) if data['ip'] else None, data['ice'])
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
        if host.kind == 'ny' and guide:
            server.roots = {pid for pid, _ in runtime.chrome_processes(runtime.user_processes('/bin/ps'), profile)}
            if len(server.roots) != 1 or runtime.chrome_running('/bin/ps',profile,port) != 'matching':
                return None, 'unknown'
            guide(url)
        elif host.kind == 'managed':
            subprocess.run([str(host.entry), 'chrome', 'open', url],
                           stdin=subprocess.DEVNULL, capture_output=True, timeout=40, check=True,
                           env={'HOME':str(os.path.expanduser('~')), 'PATH':'/usr/bin:/bin:/usr/sbin:/sbin'})
        else:
            return None, 'unknown'
        while server.result is None and time.monotonic() < server.deadline:
            server.handle_request()
        return server.result or (None, 'unknown')
