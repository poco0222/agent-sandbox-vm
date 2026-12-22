"""No user browser, account, or public network required."""
from hashlib import sha256
import json
import shutil
import subprocess
import unittest
from contextlib import closing
from http.client import HTTPConnection
from threading import Thread
from types import SimpleNamespace
from unittest.mock import patch
from urllib.parse import urlsplit

from native import runtime
from vmsetup import acceptance, browser_probe, network_probe
from test_host_environments import HostCase


class NetworkEvidence(unittest.TestCase):
    def test_exit_location_uses_only_the_dedicated_proxy_and_public_fields(self):
        report = dict(ip='8.8.8.8', timezone='Asia/Tokyo', country='JP', city='Tokyo', extra='private')
        with patch('subprocess.run', return_value=SimpleNamespace(stdout=json.dumps(report))) as fetch:
            self.assertEqual(acceptance.exit_location(1234), dict(egress_ip='8.8.8.8', timezone='Asia/Tokyo',
                                                                  meta=dict(country='JP', city='Tokyo')))
            args = fetch.call_args.args[0]
            self.assertEqual(args[args.index('--proxy')+1], 'http://127.0.0.1:1234')
            self.assertEqual(args[args.index('--noproxy')+1], '')
            self.assertEqual(args[-1], 'https://ipinfo.io/json')

    def test_route_lookup_is_separate_and_numeric(self):
        valid = b'   route to: ::\ndestination: default\n  interface: en0\n'
        missing = b'route: writing to routing socket: not in table\n'
        cases = [
            (0, b'', missing, 'absent'), (1, b'', missing, 'absent'),
            (0, valid, missing, 'absent'), (0, missing, b'', 'absent'),
            (0, b'', b'', 'unknown'), (0, b'unexpected', b'', 'unknown'),
            (0, b'destination: default\n', b'', 'unknown'),
            (0, b'destination: ::1\ninterface: lo0\n', b'', 'unknown'),
            (0, valid, b'denied', 'unknown'), (1, valid, b'', 'unknown'),
            (0, valid, b'', 'found'), (0, valid.replace(b'default', b'::'), b'', 'found'),
        ]
        for index, (code, out, err, state) in enumerate(cases):
            with self.subTest(index=index), patch('subprocess.run',return_value=subprocess.CompletedProcess([],code,out,err)) as run:
                self.assertEqual(acceptance.local_route(),state)
                self.assertEqual(run.call_args.args[0],['/sbin/route','-n','get','-inet6','default'])
                self.assertEqual(run.call_args.kwargs['env'],{'LC_ALL':'C'})

    def test_ny_browser_requires_existing_process_and_never_launches(self):
        host=SimpleNamespace(kind='ny')
        calls=[]
        def guide(url):
            def submit():
                target=urlsplit(url)
                for path,body in [('/begin',{}),('/result',dict(ice='empty',ip='',ipv6='unknown'))]:
                    with closing(HTTPConnection(target.netloc,timeout=3)) as conn:
                        conn.request('POST',path,json.dumps(body),{'Origin':'http://'+target.netloc,
                                     'X-Probe':target.fragment,'Content-Type':'application/json'})
                        calls.append(conn.getresponse().status)
            self.sender=Thread(target=submit)
            self.sender.start()
        with patch.object(runtime,'user_processes',return_value=[]), \
                patch.object(runtime,'chrome_processes',return_value=[]) as processes, \
                patch.object(runtime,'chrome_running',return_value='matching'), \
                patch.object(browser_probe,'birth',return_value=(1,0)), patch.object(browser_probe,'peer',return_value=True), \
                patch('subprocess.run',side_effect=AssertionError):
            self.assertEqual(browser_probe.measure(host,'test',1234,guide),None)
            processes.return_value=[(42,[])]
            self.assertEqual(browser_probe.measure(host,'test',1234,guide),(None,'empty','unknown',(42,(1,0))))
            self.sender.join(5)
            self.assertEqual(calls,[200,200])

    def test_proxy_path_requires_unique_live_socket_and_selected_chain(self):
        listener = dict(name='dedicated',proxy='group')
        meta = dict(network='tcp', type='HTTPS', sourceIP='127.0.0.1', sourcePort='1234',
                    inboundIP='127.0.0.1', inboundPort=1235, inboundName='dedicated',
                    host='api.ipify.org', specialProxy='group', destinationPort=443, destinationIP='192.0.2.1')
        record = dict(metadata=meta,chains=['exit','group'])
        def match(rows, chain=('group','exit'), node=None):
            return network_probe.host_connection(rows,1234,1235,listener,list(chain),1,node)
        other = dict(record,metadata=dict(meta,sourcePort=2234))
        self.assertEqual(match([other,record]),'pass')
        for rows in ([],[other],[record,record],[dict(record,chains=[])]):
            self.assertEqual(match(rows),'unknown')
        for key in ('host','specialProxy','inboundName','destinationPort','type'):
            self.assertEqual(match([dict(record,metadata=dict(meta,**{key:'other'}))]),'fail')
            self.assertEqual(match([dict(record,metadata=dict(meta,**{key:''}))]),'unknown')
        self.assertEqual(match([dict(record,chains=['other','group'])]),'fail')
        node = dict(type='wireguard',server='192.0.2.2',port=1236,**{'dialer-proxy':'relay'})
        chain = ('group','exit','relay','first')
        inner = dict(metadata=dict(type='Inner',network='udp',destinationIP=node['server'],destinationPort=1236),
                     chains=['first','relay'])
        self.assertEqual(match([record],chain,node),'unknown')
        self.assertEqual(match([record,dict(inner,chains=['other'])],chain,node),'unknown')
        self.assertEqual(match([record,inner],chain,node),'pass')

    def test_legacy_group_dialer_requires_matching_host_transport_and_chain(self):
        listener = dict(name='entry', proxy='group')
        source = dict(network='tcp', type='HTTPS', sourceIP='127.0.0.1', sourcePort=1234,
                      inboundIP='127.0.0.1', inboundPort=1235, inboundName='entry',
                      host='api.ipify.org', specialProxy='group', destinationPort=443)
        outer = dict(metadata=source, chains=['exit','group'])
        chain = ['group','exit','relay','first']
        node = dict(type='http', server='Edge.Example.Test.', port=1236, **{'dialer-proxy':'relay'})
        meta = dict(type='Inner', host='edge.example.test', destinationIP='192.0.2.2',
                    destinationPort='1236', network='tcp')
        def match(config=node, evidence=meta, hops=('first','relay'), legacy=True):
            inner = dict(metadata=evidence, chains=list(hops))
            return network_probe.host_connection([outer,inner],1234,1235,listener,chain,1,config,legacy=legacy)
        with patch('socket.getaddrinfo',side_effect=AssertionError):
            self.assertEqual(match(legacy=False),'unknown')
            self.assertEqual(match(dict(node,server='192.0.2.2')),'pass')
            for ip in ('','192.0.2.2'):
                with self.subTest(ip=ip):
                    self.assertEqual(match(evidence=dict(meta,destinationIP=ip)),'pass')
            for kind in ('tuic','hysteria','Hysteria2','WireGuard'):
                with self.subTest(kind=kind):
                    literal = dict(node,type=kind,server='192.0.2.2')
                    self.assertEqual(match(literal,dict(meta,host='',network='udp')),'pass')
                    self.assertEqual(match(literal,dict(meta,host='')),'unknown')
                    self.assertEqual(match(dict(node,type=kind),dict(meta,network='udp')),'pass')
                    self.assertEqual(match(literal,dict(meta,network='udp'),legacy=False),'unknown')
            for change in (dict(host=''), dict(host='notedge.example.test'), dict(host='edge.example.test.bad'),
                           dict(host='edge.example.test..'), dict(network='udp'), dict(destinationPort='443'),
                           dict(type='HTTPS'), dict(destinationIP='malformed')):
                self.assertEqual(match(evidence=dict(meta,**change)),'unknown')
            self.assertEqual(match(hops=('first','other')),'unknown')
            self.assertEqual(match(dict(node,server='192.0.2.3'),dict(meta,host='192.0.2.3')),'unknown')
            with patch.dict(source,sourcePort=3333):
                self.assertEqual(match(),'unknown')

    def test_bound_path_uses_pid_checked_controller_and_one_tls_stream(self):
        import ipaddress
        import ssl
        from unittest.mock import MagicMock
        listener=dict(name='dedicated',proxy='group')
        group={'type':'Selector','now':'exit','all':['exit']}
        proxies={'group':group,'exit':{'type':'WireGuard'}}
        meta=dict(network='tcp',type='HTTPS',sourceIP='127.0.0.1',sourcePort=8081,
                  inboundIP='127.0.0.1',inboundPort='8082',inboundName='dedicated',
                  host='api.ipify.org',specialProxy='group',destinationPort='443')
        reply=dict(connections=[dict(metadata=meta,chains=['exit','group'])])
        ip=ipaddress.IPv4Address('203.0.113.8')
        raw,context=MagicMock(),MagicMock()
        raw.getsockname.return_value=('127.0.0.1',8081)
        raw.recv.return_value=b'HTTP/1.1 200 OK\r\n\r\n'
        with patch.object(runtime,'read_listener',return_value=(None,'socket',None,{},listener)), \
                patch.object(network_probe,'controller_path',return_value='fixture'), \
                patch.object(network_probe,'LocalFiles'), patch.object(network_probe,'document') as config, \
                patch.object(runtime,'listener_owner',return_value=(42,)), \
                patch.object(network_probe,'api_get') as get, patch('socket.socket') as create, \
                patch('ssl.SSLContext',return_value=context) as factory, \
                patch.object(network_probe,'read_ipv4',return_value=ip) as read:
            from pathlib import Path
            create.return_value.__enter__.return_value=raw
            def run():
                get.side_effect=[dict(proxies=proxies),reply]
                return network_probe.host_ipv4(Path('/fixture'),8082,'group',42,ip)
            config.return_value={}
            self.assertEqual(run(),('pass',True,True))
            for call in get.call_args_list:
                self.assertEqual(call.kwargs,{'pid':42})
            raw.connect.assert_called_once_with(('127.0.0.1',8082))
            self.assertIn(b'CONNECT api.ipify.org:443 ',raw.sendall.call_args.args[0])
            factory.assert_called_once_with(ssl.PROTOCOL_TLS_CLIENT)
            context.wrap_socket.assert_called_once_with(raw,server_hostname='api.ipify.org')
            read.assert_called_once_with(context.wrap_socket.return_value.__enter__.return_value)
            config.return_value={'proxies':[{'name':'exit','remote-dns-resolve':True,'dns':['fixture']}]}
            read.return_value=ipaddress.IPv4Address('203.0.113.9')
            self.assertEqual(run(),('pass',False,False))
            with patch.dict(meta,host='other'):
                self.assertEqual(run(),('fail',None,False))
            context.wrap_socket.side_effect=ssl.SSLCertVerificationError('private')
            self.assertEqual(run(),('unknown',None,False))
            self.assertEqual(read.call_count,2)

    def test_bound_https_read_rejects_redirects_truncation_and_large_body(self):
        from io import BytesIO
        from unittest.mock import MagicMock
        stream = MagicMock()
        body = b'203.0.113.8'
        for code, length, data in [(302,11,body), (200,12,body), (200,129,body.ljust(129)), (200,3,b'bad')]:
            stream.makefile.return_value=BytesIO(f'HTTP/1.1 {code} OK\r\nContent-Length: {length}\r\n\r\n'.encode()+data)
            with self.assertRaises(ValueError):
                network_probe.read_ipv4(stream)
        stream.makefile.return_value=BytesIO(b'HTTP/1.1 200 OK\r\nContent-Length: 11\r\n\r\n'+body)
        self.assertEqual(str(network_probe.read_ipv4(stream)),body.decode())
        stream.sendall.assert_called_with(b'GET / HTTP/1.1\r\nHost: api.ipify.org\r\nConnection: close\r\n\r\n')

    def test_curl_evidence(self):
        cases = [
            (0, '2001:db8::1\n200:200', 'reachable'), (0, 'bad\n200:200', 'unknown'),
            (56, '\n403:000', 'denied'), (56, '\n200:000', 'closed'),
            (56, '\n407:000', 'unknown'), (56, '', 'unknown'),
            (35, '\n200:000', 'tls'), (60, '\n200:000', 'tls'), (28, '\n000:000', 'timeout'),
            (6, '\n000:000', 'dns'), (7, '\n000:000', 'unknown'), (22, '\n200:403','unknown'),
        ]
        for code,out,expected in cases:
            with self.subTest(code=code,expected=expected), patch('subprocess.run',
                    return_value=subprocess.CompletedProcess([],code,out,'sensitive detail')) as run:
                self.assertEqual(runtime.ipv6_probe(1234,{'curl':'fixed'}),expected)
                args=run.call_args.args[0]
                self.assertIn('--proxy',args)
                self.assertIn('%{http_connect}',args[args.index('--write-out')+1])
                self.assertNotIn('sensitive',runtime.IPV6_DETAILS[expected])
        with patch('subprocess.run',side_effect=subprocess.TimeoutExpired('curl',8)):
            self.assertEqual(runtime.ipv6_probe(1234,{'curl':'fixed'}),'timeout')

    @unittest.skipUnless(shutil.which('node'),'Node required only for development')
    def test_related_addresses_and_browser_ipv6(self):
        harness = r"""
const script=require("fs").readFileSync(0,"utf8"),vm=require("vm");
(async()=>{
 for(const [candidate,ice] of [
    [{address:"host.local",relatedAddress:"192.168.1.4"},"private4"],
    [{address:"host.local",candidate:"candidate:1 1 udp 10 host.local 10 typ srflx raddr 2606:4700::1 rport 2"},"public6"],
    [{address:"0.0.0.0",relatedAddress:"::"},"placeholder"],
    [{address:"not-an-address"},"invalid"],
    [{address:"fd00::1"},"private6"],
    [{address:"fe80::1",relatedAddress:"8.8.8.8"},"private6+public4"],
    [{address:"other.local",candidate:"candidate:1 1 udp 10 other.local 10 typ relay raddr 0.0.0.0 rport 0"},"placeholder"],
    [{address:"8.8.8.8"},"public4"],
 ]) for(const value of ["2606:4700::1","cors","invalid","redirect"]) {
    let result, v6=0;
    class RTC {
      createDataChannel(){}
      createOffer(){return {}}
      setLocalDescription(){
        this.onicecandidate({candidate});
        this.onicecandidate({candidate:null});
      }
      close(){}
    }
    await vm.runInNewContext(script,{RTCPeerConnection:RTC,URL,history:{replaceState(){}},
      document:{querySelector(){return {}}},location:{hash:'#fake'},setTimeout(){},
      AbortSignal:{timeout(){}},fetch:async(url,opt)=>{
        if(url==='/result')result=JSON.parse(opt.body);
        if(url==='https://api6.ipify.org'){
          v6++;
          if(opt.credentials!=="omit"||opt.redirect!=="error"||opt.referrerPolicy!=="no-referrer")throw Error();
          if(value==="cors")throw Error();
          return new Response(value,{status:value==="redirect"?302:200});
        }
        return new Response("");
      }});
    if (!result || result.ice!==ice || v6!==1 || result.ipv6!==(value.includes(":")?"reachable":"unknown") ||
        /192\.168|2606:|fd00:|8\.8|host\.local/.test(JSON.stringify(result)))throw Error(JSON.stringify(result));
 }
})().catch(e=>{console.error(e);process.exitCode=1})
"""
        result=subprocess.run(['node','-e',harness],input=browser_probe.SCRIPT,text=True,capture_output=True,timeout=8)
        self.assertEqual(result.returncode,0,result.stderr)

    @unittest.skipUnless(shutil.which('node'),'Node required only for development')
    def test_browser_script(self):
        harness = """
const script=require("fs").readFileSync(0,"utf8");
const vm=require("vm");
(async()=>{
  let results=[];
  for(const mode of ['empty','mdns','private4','timeout','stun_error','init_error','negotiation_error']) {
    let result, timeout;
    class RTC {
      constructor(){if(mode==='init_error')throw Error()}
      createDataChannel(){}
      createOffer(){return mode==='negotiation_error'?Promise.reject(Error()):Promise.resolve({})}
      setLocalDescription(){
        if(mode==='timeout'){timeout();return}
        if(mode==='stun_error')this.onicecandidateerror({});
        if(['mdns','private4'].includes(mode))
          this.onicecandidate({candidate:{address:mode==='mdns'?'private.local':'192.0.2.1'}});
        this.onicecandidate({candidate:{candidate:''}});
        if(mode==='empty'){
          this.iceGatheringState='complete';
          this.onicegatheringstatechange();
        } else this.onicecandidate({candidate:null});
      }
      close(){}
    }
    await vm.runInNewContext(script,{RTCPeerConnection:RTC, history:{replaceState(){}},
      document:{querySelector(){return {}}}, location:{hash:'#fake'}, setTimeout:(f,t)=>t?timeout=f:f(),
      AbortSignal:{timeout(){}}, fetch:async(url,opt)=>{
        if(url==='/result')result=JSON.parse(opt.body);
        return {ok:true,text:async()=>''};
      }});
    if (!result || result.ice!==mode || JSON.stringify(result).includes('192.0.2.1'))throw Error(mode);
    results.push(result.ice);
  }
  console.log(JSON.stringify(results));
})().catch(e=>{console.error(e);process.exitCode=1})
"""
        result=subprocess.run(['node','-e',harness],input=browser_probe.SCRIPT,text=True,capture_output=True,timeout=8)
        self.assertEqual(result.returncode,0,result.stderr)
        self.assertEqual(set(json.loads(result.stdout)),set(browser_probe.ICE)-{'invalid','placeholder'}|{'private4'})


class NYEvidence(HostCase):
    def setUp(self):
        super().setUp()
        self.original()
        self.chrome=self.mock(patch.object(runtime,'chrome_running',return_value='matching'))
        self.mock(patch.object(runtime,'user_processes',return_value=[]))
        self.subject=dict(kind='host',name='ny',phase='before')

    def test_ny_static_evidence_requires_exact_launcher_and_whole_entry(self):
        host = next(h for h in acceptance.environments.discover(self.mac.home) if h.kind == 'ny')
        def state():
            rows = self.post('local/checks', {'name':'ny'})['items']
            return next(r['state'] for r in rows if r['title'] == '命令环境隔离')
        self.assertEqual(state(), 'unknown')  # markers in a comment followed by exit 99
        original = host.entry.read_bytes()
        launcher = host.launcher.read_bytes()
        with patch.object(acceptance, 'NY_ENTRY_SHA256', sha256(original).hexdigest()):
            self.assertEqual(state(), 'pass')
            host.entry.write_bytes(original + b'# drift')
            self.assertEqual(state(), 'unknown')
            host.entry.write_bytes(b'#!/bin/sh\nexit 99\n')
            self.assertEqual(state(), 'unknown')
            host.entry.write_bytes(original)
            host.launcher.write_bytes(launcher.replace(b'"$@"', b'$@'))
            self.assertEqual(state(), 'fail')
            host.launcher.write_bytes(launcher)
            host.entry.chmod(0o722)
            self.assertEqual(state(), 'fail')

    def test_core_permission_requires_explicit_null_and_running_network(self):
        for checks, state in [({'network':True, 'core_file':None}, 'review'),
                              ({'network':True}, 'unknown'), ({'network':False, 'core_file':None}, 'unknown'),
                              ({'network':True, 'core_file':False}, 'fail')]:
            inspected = dict(ready=False, checks=checks, networkMessage=runtime.network_notice(checks) if checks['network'] else '异常')
            with self.subTest(checks=checks), patch.object(acceptance.hosts, 'inspect', return_value=inspected):
                rows = acceptance.host_report('ny', False)
                self.assertEqual(next(r['state'] for r in rows if r['title']=='内核文件'), state)
                self.assertEqual(runtime.CORE_NOTICE in str(rows), state == 'review')

    def test_ny_does_not_require_managed_cli(self):
        (self.mac.bin / 'claude').write_text('2.1.341')
        with patch('native.dependencies.resolve_cli', side_effect=AssertionError):
            self.assertEqual(self.post('accept/read',self.subject)['items'][0]['state'], 'pass')
            self.assertTrue(self.post('local/list')['hosts'][0]['ready'])

    def test_ny_immutable_and_inconclusive_denies_browser(self):
        self.mock(patch.object(runtime,'ipv6_probe',return_value='tls'))
        report=self.post('accept/read',self.subject)
        with patch.object(browser_probe,'measure',side_effect=AssertionError):
            data=self.post('accept/test',dict(self.subject,ticket=report['ticket'],confirmed=True))
        self.assertIn('TLS',data['items'][-3]['detail'])
        self.assertEqual(data['items'][-3]['state'],'unknown')
        self.assertEqual(data['items'][-1]['state'],'untested')
        self.assertNotIn('203.0.113',json.dumps(data))
        self.assertEqual(next(r['state'] for r in data['items'] if r['title']=='命令环境隔离'),'unknown')
        detail=self.post('local/verify',{'name':'ny','confirmed':True})
        self.assertIn('TLS',detail['ipv6Probe'])

    def test_ny_running_only_and_explicit_guide(self):
        self.chrome.return_value='stopped'
        with patch.object(browser_probe,'measure',side_effect=AssertionError):
            report=self.post('accept/read',self.subject)
            data=self.post('accept/test',dict(self.subject,ticket=report['ticket'],confirmed=True))
            self.assertEqual(data['items'][-1]['state'],'untested')
        self.chrome.return_value='matching'
        report=self.post('accept/read',self.subject)
        def sample(host,profile,port,guide):
            guide('synthetic')
            self.assertEqual(self.post('accept/guide',{'ticket':report['ticket']})['guide'],'synthetic')
            self.post('accept/guide',{'ticket':'other'},expected=409)
            return host.data()[4],'empty','unknown',self.root_probe.return_value
        with patch.object(browser_probe,'measure',side_effect=sample):
            data=self.post('accept/test',dict(self.subject,ticket=report['ticket'],confirmed=True))
        self.assertEqual(data['items'][-1]['state'],'observed')
        self.assertIn('零候选',data['items'][-1]['detail'])
        self.post('accept/guide',{'ticket':report['ticket']},expected=409)


class WebTunnelEvidence(unittest.TestCase):
    def test_only_precert_syscall_is_eligible_on_web(self):
        syscall = '* TLS handshake, Client hello (1):\n* LibreSSL SSL_connect: SSL_ERROR_SYSCALL in connection\n'
        output = '\n200:000\n0:0.000000'
        for code,out,error in [(35,output,syscall),(35,output,'TLS alert'),(35,output,'< '+syscall),
                               (35,output.replace('200','407'),syscall),(35,output.replace('000\n0','000\n1'),syscall),
                               (35,'body'+output,syscall),(35,'\n200:000',syscall),
                               (35,output,syscall.splitlines()[1]),(35,output,syscall+'* TLS alert'),
                               (35,output,syscall+'* Server hello'),
                               (35,output,'* TLS handshake, Certificate (11):\n'+syscall),
                               (60,output,syscall),(6,output,syscall),(28,output,syscall)]:
            eligible = (code,out,error)==(35,output,syscall)
            with patch('subprocess.run',return_value=subprocess.CompletedProcess([],code,out,error)) as call:
                result=runtime.ipv6_probe(1234,{'curl':'fixed'},web=True)
                self.assertEqual(result=='handshake_eof',eligible)
                self.assertNotIn('--insecure',call.call_args.args[0])
                self.assertNotIn('-k',call.call_args.args[0])
                self.assertNotIn(result,runtime.IPV6_SIGNALS)
                self.assertNotIn(runtime.ipv6_probe(1234,{'curl':'fixed'}),runtime.IPV6_SIGNALS)
        for code,out,expected in [(56,'\n403:000','denied'), (56,'\n200:000','closed'),
                                  (0,'2001:db8::1\n200:200','reachable')]:
            with patch('subprocess.run',return_value=subprocess.CompletedProcess([],code,out+'\n0:0.000000','')):
                self.assertEqual(runtime.ipv6_probe(1234,{'curl':'fixed'},web=True),expected)

    def test_loopback_connect_control_and_incomplete_evidence(self):
        import socket
        import time
        good=b'HTTP/1.1 200 Connection established\r\nX-Proxy: ok\r\n\r\n'
        v6=b'api6.ipify.org:443'
        v4=b'api.ipify.org:443'
        def run(replies):
            requests=[]
            with socket.socket() as listener:
                listener.bind(('127.0.0.1',0))
                listener.listen()
                listener.settimeout(1)
                def serve():
                    for header,hold in replies:
                        with listener.accept()[0] as peer:
                            peer.settimeout(1)
                            raw=b''
                            while b'\r\n\r\n' not in raw:
                                part=peer.recv(4096)
                                if not part:return
                                raw+=part
                            peer.sendall(header)
                            time.sleep(hold)
                            peer.shutdown(socket.SHUT_WR)
                            requests.append(raw+peer.recv(4096))
                thread=Thread(target=serve,daemon=True)
                thread.start()
                result=acceptance.tunnel_comparison(listener.getsockname()[1])
                thread.join(2)
                self.assertFalse(thread.is_alive())
                self.assertEqual(len(requests),len(replies))
                for raw,authority in zip(requests,(v6,v6,v4)):
                    self.assertEqual(raw,b'CONNECT '+authority+b' HTTP/1.1\r\nHost: '+authority+b'\r\n\r\n')
                return result
        with patch.object(acceptance,'EARLY_EOF',.09),patch.object(acceptance,'CONTROL_IDLE',.18):
            fast=(good,.01)
            idle=(good,.25)
            self.assertTrue(run([fast,fast,idle]))
            for replies in ([idle],[fast,idle],[fast,fast,fast],[fast,fast,(good+b'x',0)]):
                self.assertFalse(run(replies))
            for header in (good[:-2],good+b'x',b'',good.replace(b'200',b'407'),good.replace(b'200',b'2000'),
                           good.replace(b'X-Proxy: ok',b'Broken'),good.replace(b'X-Proxy: ok',b'Content-Length: 1'),
                           good.replace(b'X-Proxy: ok',b'Connection: close'),
                           good.replace(b'X-Proxy: ok',b'Transfer-Encoding: chunked')):
                self.assertFalse(run([(header,0)]))


class HostComparison(HostCase):
    def setUp(self):
        super().setUp()
        self.original()
        self.mock(patch.object(runtime,'chrome_running',return_value='matching'))
        self.mock(patch.object(runtime,'user_processes',return_value=[]))
        self.network['dns']={'enable':True,'ipv6':False}
        self.effective()
        self.subject=dict(kind='host',name='ny',phase='before')
        self.compare=self.mock(patch.object(acceptance,'tunnel_comparison',return_value=True))
        self.sample=self.mock(patch.object(browser_probe,'measure',return_value=(None,'empty','unknown',self.root_probe.return_value)))
        runtime.ipv6_probe.return_value='handshake_eof'

    def active(self):
        report=self.post('accept/read',self.subject)
        return self.post('accept/test',dict(self.subject,ticket=report['ticket'],confirmed=True))

    def detail(self):
        return self.post('local/verify',{'name':self.subject['name'],'confirmed':True})

    def observe(self):
        return self.post('local/checks', {'name':self.subject['name']})

    def test_online_eligibility_uses_local_gate(self):
        self.assertTrue(self.post("accept/read", self.subject)["can_measure"])
        with patch.dict(self.live.return_value[1],mode="global"):
            self.assertFalse(self.post("accept/read", self.subject)["can_measure"])

    def test_read_drift_revokes_both_phases(self):
        old=self.active()
        other=dict(self.subject,phase='after')
        second=self.post('accept/read',other)
        revision=self.server.host_epoch['ny']
        report=acceptance.host_report
        def drift(*args,**kwargs):
            items=report(*args,**kwargs)
            acceptance.local_route.return_value='found'
            return items
        with patch.object(acceptance,'host_report',side_effect=drift), patch.object(acceptance,'local_route',return_value='absent'):
            self.assertTrue(self.post('accept/read',self.subject,expected=409)['changed'])
        self.assertGreater(self.server.host_epoch['ny'],revision)
        for subject,ticket in ((self.subject,old),(other,second)):
            stale=self.post('accept/current',dict(subject,ticket=ticket['ticket']),expected=409)
            self.assertNotIn('changed',stale)

    def test_transient_drift_inside_read_cancels_inflight_detail(self):
        self.observe()
        report=acceptance.host_report
        def transient(*args,**kwargs):
            with patch.dict(self.live.return_value[1],mode='global'):
                return report(*args,**kwargs)
        def during_verify(*args):
            self.post('local/verify',dict(name='ny',confirmed=True),expected=409)
            self.post('checkup/scan',{},expected=409)
            with patch.object(acceptance,'host_report',side_effect=transient):
                self.assertTrue(self.post('accept/read',self.subject,expected=409)['changed'])
        runtime.check_proxy.side_effect=during_verify
        self.post('local/verify',dict(name='ny',confirmed=True),expected=409)
        runtime.check_proxy.assert_called_once()
        self.assertFalse(self.observe()['problem'])

    def test_read_without_ticket_advances_observation_once(self):
        self.network['proxies'].append(dict(name='spare',type='http'))
        self.network['proxy-groups'][0]['proxies'].append('spare')
        self.effective()
        group=self.live.return_value[3][self.network['proxy-groups'][0]['name']]
        for field,change in ((group,dict(now='spare')),(self.live.return_value[1],dict(mode='global'))):
            with self.subTest(change=change):
                self.observe()
                revision=self.detail()['revision']
                self.assertFalse(self.server.tickets)
                with patch.dict(field,change):
                    self.assertTrue(self.post('accept/read',self.subject).get('changed'))
                    self.assertFalse(self.post('accept/read',self.subject).get('changed'))
                    self.assertEqual(self.server.host_epoch['ny'],revision+1)
                self.assertEqual(self.observe()['revision'],revision+2)
                self.assertFalse(self.observe()['changed'])

    def test_local_failure_or_drift_revokes_offline_across_phases(self):
        for step in ('local','verify','test'):
            with self.subTest(step=step):
                other=dict(self.subject,phase='after')
                offline=self.post('accept/read',other)
                if step=='local':
                    with patch.dict(self.live.return_value[1],mode='global'):
                        self.assertIsNone(self.detail()['online'])
                else:
                    def drift(port):
                        acceptance.local_route.return_value='found'
                        return True
                    with patch.object(acceptance,'tunnel_comparison',side_effect=drift), patch.object(acceptance,'local_route',return_value='absent'):
                        if step=='verify':
                            self.post('local/verify',dict(name='ny',confirmed=True),expected=422)
                        else:
                            ticket=self.post('accept/read',self.subject)['ticket']
                            self.post('accept/test',dict(self.subject,ticket=ticket,confirmed=True),expected=409)
                self.post('accept/current',dict(other,ticket=offline['ticket']),expected=409)

    def test_current_allows_only_unique_matching_browser_to_open(self):
        self.chrome_stopped_for_deploy()
        self.subject['name']='work'
        other=dict(self.subject,phase='after')
        for state,root in (('different',None),('matching',None),('matching',self.root_probe.return_value)):
            with self.subTest(state=state,unique=bool(root)):
                runtime.chrome_running.return_value='stopped'
                offline=self.post('accept/read',other)
                ticket=self.post('accept/read',self.subject)['ticket']
                def opened(*args):
                    runtime.chrome_running.return_value=state
                    with patch.object(browser_probe,'root',return_value=root):
                        stale=self.post('accept/current',dict(other,ticket=offline['ticket']),expected=409)
                        self.assertTrue(stale['changed'])
                    runtime.chrome_running.return_value='matching'
                    return None,'empty','unknown',self.root_probe.return_value
                self.sample.side_effect=opened
                self.post('accept/test',dict(self.subject,ticket=ticket,confirmed=True),expected=200 if root else 409)

    def test_visible_observation_revokes_first_failure_and_never_resurrects(self):
        old=self.active()
        first=self.observe()
        runtime.check_proxy.reset_mock()
        runtime.ipv6_probe.reset_mock()
        self.sample.reset_mock()
        with patch.dict(self.live.return_value[1],mode='global'):
            bad=self.observe()
            self.assertIn('规则模式',bad['problem'])
            self.assertGreater(bad['revision'],first['revision'])
            self.assertNotIn(old['ticket'],self.server.tickets)
            self.assertFalse(self.observe()['changed'])
        recovered=self.observe()
        self.assertFalse(recovered['problem'])
        self.assertIn('恢复',recovered['change'])
        self.post('accept/current',dict(self.subject,ticket=old['ticket']),expected=409)
        self.live.side_effect=ValueError('sensitive')
        unknown=self.observe()
        self.assertIsNone(unknown['checks']['network'])
        self.assertIn('无法核实',unknown['problem'])
        self.assertNotIn('sensitive',str(unknown))
        runtime.check_proxy.assert_not_called()
        runtime.ipv6_probe.assert_not_called()
        self.sample.assert_not_called()

    def test_first_changed_acceptance_invalidates_other_phase_and_late_results(self):
        old=self.active()
        subject=dict(self.subject, phase='after')
        another=self.post('accept/read',subject)
        with patch.dict(self.live.return_value[1],mode='global'):
            self.post('accept/current',dict(subject,ticket=another['ticket']),expected=409)
        self.post('accept/current',dict(self.subject,ticket=old['ticket']),expected=409)
        prior=self.active()
        with patch.dict(self.live.return_value[1],mode='global'):
            self.assertTrue(self.post('accept/read',subject)['changed'])
        self.post('accept/current',dict(self.subject,ticket=prior['ticket']),expected=409)

    def test_selection_reload_chrome_and_cli(self):
        import io
        import launcher
        from contextlib import redirect_stdout
        node=self.network['proxies'][0]
        node['dialer-proxy']='relay'
        self.network['proxies'] += [dict(name='relay',type='http'),dict(name='spare',type='http')]
        self.effective()
        first=self.observe()
        self.assertFalse(first['problem'])
        self.assertNotIn('示例节点',str(first))
        self.assertNotIn('17899',str(first))
        self.assertIn('内核文件',first['notice'])
        self.mac.effective.touch()
        reload=self.observe()
        self.assertIn('重新加载',reload['change'])
        self.assertFalse(reload['problem'])
        other_tab=self.observe()
        self.assertEqual(other_tab['change'],reload['change'])
        self.assertFalse(other_tab['changed'])
        node['dialer-proxy']='spare'
        self.effective()
        self.assertIn('中转',self.observe()['change'])
        node['port']=4433
        self.effective()
        self.assertIn('落地',self.observe()['change'])
        self.network['proxy-groups'][0]['proxies']=['relay']
        self.effective()
        self.assertIn('落地',self.observe()['change'])
        runtime.chrome_running.return_value='stopped'
        stopped=self.observe()
        self.assertFalse(stopped['problem'])
        self.assertIn('退出',stopped['change'])
        runtime.chrome_running.return_value='different'
        self.assertIn('Chrome',self.observe()['problem'])
        runtime.chrome_running.return_value='matching'
        with patch.object(launcher.instances,'discover',return_value=({},[])):
            def status():
                out=io.StringIO()
                with redirect_stdout(out):
                    launcher.status()
                return out.getvalue()
            self.assertIn('本机网络启动检查通过',status())
            with patch.dict(self.live.return_value[1],ipv6=True):
                self.assertIn('IPv6',status())
            self.live.side_effect=ValueError()
            self.assertIn('无法核实',status())
        runtime.check_proxy.assert_not_called()

    def test_inflight_detail_and_acceptance_lose_to_change_and_recovery(self):
        from concurrent.futures import ThreadPoolExecutor
        from threading import Event
        self.observe()
        for detail in (True,False):
            started,released=Event(),Event()
            def wait(*args):
                started.set()
                self.assertTrue(released.wait(12))
                return None,'empty','unknown',self.root_probe.return_value
            if detail:
                path='local/verify'
                body={'name':'ny','confirmed':True}
                target=runtime.check_proxy
            else:
                path='accept/test'
                body=dict(self.subject,ticket=self.post('accept/read',self.subject)['ticket'],confirmed=True)
                target=self.sample
            with ThreadPoolExecutor(1) as pool, patch.object(target,'side_effect',wait):
                future=pool.submit(self.post,path,body,expected=409)
                try:
                    self.assertTrue(started.wait(10))
                    with patch.dict(self.live.return_value[1],tun={'enable':False}):
                        self.assertTrue(self.observe()['problem'])
                    self.assertFalse(self.observe()['problem'])
                finally:
                    released.set()
                future.result(15)

    def test_observer_allows_sampling_to_open_managed_chrome_and_isolates_hosts(self):
        self.chrome_stopped_for_deploy()
        original=self.active()
        self.subject['name']='work'
        runtime.chrome_running.return_value='stopped'
        self.observe()
        def opened(*args):
            runtime.chrome_running.return_value='matching'
            self.assertFalse(self.observe()['problem'])
            return None,'empty','unknown',self.root_probe.return_value
        self.sample.side_effect=opened
        report=self.active()
        self.post('accept/current',dict(self.subject,ticket=report['ticket']))
        runtime.chrome_running.return_value='different'
        self.assertIn('Chrome',self.observe()['problem'])
        self.assertNotIn(report['ticket'],self.server.tickets)
        self.assertIn(original['ticket'],self.server.tickets)

    def test_ipv6_conflict_or_unknown_revokes_online_only(self):
        for signal in ('reachable', 'timeout'):
            for path in ('detail', 'active'):
                with self.subTest(signal=signal, path=path):
                    runtime.ipv6_probe.return_value='closed'
                    old=self.active()
                    offline=self.post('accept/read',self.subject)
                    runtime.ipv6_probe.return_value=signal
                    if path=='detail':
                        self.assertFalse(self.detail()['online'])
                    else:
                        self.active()
                    self.post('accept/current',dict(self.subject,ticket=old['ticket']),expected=409)
                    self.post('accept/current',dict(self.subject,ticket=offline['ticket']))

    def test_unknown_path_stops_browser_and_never_displays_private_metadata(self):
        local = self.post('accept/read',self.subject)
        self.path_probe.assert_not_called()
        self.detail()
        self.path_probe.assert_not_called()
        runtime.ipv6_probe.reset_mock()
        for path in ('fail','unknown'):
            self.path_probe.return_value=(path,None if path=='fail' else True,True)
            result = self.active()
            items = {i['title']:i for i in result['items']}
            self.assertEqual(items['域名与专用连接']['state'],path)
            self.assertEqual(items['最终 DNS 解析路径']['state'],'review')
            self.assertIn('WireGuard',items['最终 DNS 解析路径']['detail'])
            self.assertEqual(items['Claude Code 进程联网']['state'],'untested')
            self.assertEqual(items['Chrome IPv6 实测']['state'],'untested')
            self.assertNotIn('203.0.113',json.dumps(items))
        self.sample.assert_not_called()
        runtime.ipv6_probe.assert_not_called()
        self.post('accept/current',dict(self.subject,ticket=local['ticket']))

    def test_chrome_restart_with_same_pid_invalidates_sample_and_current(self):
        self.sample.return_value=(None,'private4+public6','reachable',self.root_probe.return_value)
        report=self.active()
        items={i['title']:i for i in report['items']}
        self.assertEqual(items['Chrome IPv6 实测']['state'],'fail')
        self.assertEqual(items['Chrome WebRTC 实测']['state'],'fail')
        self.assertIn('IPv4',items['Chrome WebRTC 实测']['detail'])
        self.assertIn('IPv6',items['Chrome WebRTC 实测']['detail'])
        self.root_probe.return_value=(42,(7,2))
        self.post('accept/current',dict(self.subject,ticket=report['ticket']),expected=409)
        local=self.post('accept/read',self.subject)
        self.post('accept/test',dict(self.subject,ticket=local['ticket'],confirmed=True),expected=409)

    def test_inflight_acceptance_cannot_restore_ticket_after_detail_failure(self):
        from concurrent.futures import ThreadPoolExecutor
        from threading import Event
        started, sampling, released = Event(), Event(), Event()
        def detail(host, location):
            started.set()
            self.assertTrue(sampling.wait(10))
            return dict(online=False,ipv6State='unknown')
        def sample(*args):
            sampling.set()
            self.assertTrue(released.wait(10))
            return (None,'empty','unknown',self.root_probe.return_value)
        prior = self.active()
        read = self.post('accept/read', self.subject)
        self.sample.side_effect = sample
        with ThreadPoolExecutor(2) as pool, patch.object(acceptance,'verify_exit',side_effect=detail):
            check=pool.submit(self.detail)
            self.assertTrue(started.wait(5))
            online=pool.submit(self.post,'accept/test',dict(self.subject,ticket=read['ticket'],confirmed=True),expected=409)
            try:
                self.assertFalse(check.result(12)['online'])
            finally:
                released.set()
            online.result(12)
        self.post('accept/current',dict(self.subject,ticket=prior['ticket']),expected=409)

    def test_location_is_opt_in_and_cannot_hide_an_exit_change(self):
        body = dict(name='ny', confirmed=True, location=True)
        with patch.object(acceptance, 'exit_location') as locate:
            self.post('local/verify', dict(body, confirmed=False), expected=409)
            self.assertNotIn('exit', self.detail())
            with patch.object(runtime, 'check_proxy', side_effect=runtime.SetupError):
                self.assertNotIn('exit', self.post('local/verify', body))
            locate.assert_not_called()
            locate.side_effect = OSError
            partial = self.post('local/verify', body)
            self.assertEqual(partial['exit'], {'egress_ip':'203.0.113.8'})
            locate.side_effect = None
            locate.return_value = dict(egress_ip='203.0.113.8', timezone='Asia/Tokyo')
            match = self.post('local/verify', body)
            self.assertTrue(match['online'])
            self.assertEqual(match['exit'], locate.return_value)
            locate.return_value = dict(egress_ip='203.0.113.9', timezone='Asia/Tokyo')
            mismatch = self.post('local/verify', body)
            self.assertFalse(mismatch['online'])
            self.assertTrue(mismatch['location_mismatch'])
            self.assertEqual(mismatch['exit'], {'egress_ip':'203.0.113.8'})

    def test_explicit_consent_both_views_and_managed(self):
        report=self.post('accept/read',self.subject)
        self.post('accept/test',dict(self.subject,ticket=report['ticket'],confirmed=False),expected=409)
        self.post('local/verify',{'name':'ny'},expected=409)
        self.compare.assert_not_called()
        runtime.ipv6_probe.assert_not_called()
        self.chrome_stopped_for_deploy()
        self.assertIsNone(self.post('local/verify',{'name':'work','confirmed':False})['online'])
        self.compare.assert_not_called()
        runtime.ipv6_probe.assert_not_called()
        for name in ('ny','work'):
            self.subject['name']=name
            detail=self.detail()
            report=self.active()
            row=report['items'][-3]
            self.assertEqual(row['detail'],detail['ipv6Probe'])
            self.assertIn('本次未观察到 IPv6 出口',row['detail'])
            self.assertNotIn('证书',row['detail'])
            self.assertEqual(row['state'],'observed')
            self.assertEqual(report['items'][-1]['state'],'observed')
            self.assertNotIn('203.0.113',json.dumps(report))
        self.assertEqual(self.compare.call_count,4)
        self.assertEqual(self.sample.call_count,2)

    def chrome_stopped_for_deploy(self):
        with patch.object(runtime,'chrome_running',return_value='stopped'):
            self.deploy('work')
        self.network['dns']={'enable':True,'ipv6':False}
        self.effective()

    def test_unconfirmed_results_do_not_authorize_browser(self):
        self.network['ipv6']=True
        self.effective()
        self.assertIsNone(self.detail()['online'])
        runtime.ipv6_probe.assert_not_called()
        del self.network['ipv6']
        self.effective()
        self.assertIn('未做对照', self.detail()['ipv6Probe'])
        self.network['ipv6']=False
        self.effective()
        for route in ('found','unknown'):
            acceptance.local_route.return_value=route
            self.assertEqual(self.active()['items'][-3]['state'],'unknown')
        acceptance.local_route.return_value='absent'
        self.network['dns']={'ipv6':True}
        self.effective()
        self.assertIsNone(self.detail()['online'])
        self.network['dns']={}
        self.effective()
        self.assertEqual(self.active()['items'][-3]['state'],'unknown')
        self.network['dns']={'ipv6':False}
        self.effective()
        with patch.object(acceptance.network_probe,'host_ipv4',return_value=('pass',False,False)):
            self.assertEqual(self.active()['items'][-3]['state'],'untested')
        for signal in ('tls','dns','timeout','unknown','reachable'):
            runtime.ipv6_probe.return_value=signal
            self.assertEqual(self.active()['items'][-3]['state'],'fail' if signal=='reachable' else 'unknown')
        self.compare.assert_not_called()
        runtime.ipv6_probe.return_value='handshake_eof'
        self.compare.return_value=False
        self.assertEqual(self.active()['items'][-3]['state'],'unknown')
        self.sample.assert_not_called()
        for signal in ('closed','denied'):
            runtime.ipv6_probe.return_value=signal
            self.assertEqual(self.active()['items'][-3]['state'],'observed')
        self.assertEqual(self.sample.call_count,2)

    def test_drift_during_comparison_discards_result(self):
        def drift(port):
            acceptance.local_route.return_value='found'
            return True
        self.compare.side_effect=drift
        report=self.post('accept/read',self.subject)
        self.post('accept/test',dict(self.subject,ticket=report['ticket'],confirmed=True),expected=409)
        self.sample.assert_not_called()
        acceptance.local_route.return_value='absent'
        self.compare.side_effect=lambda port:self.effective() or True
        self.post('local/verify',{'name':'ny','confirmed':True},expected=422)

    def test_route_change_invalidates_observation(self):
        result=self.active()
        self.assertEqual(result['items'][-3]['state'],'observed')
        acceptance.local_route.return_value='found'
        self.post('accept/current',dict(self.subject,ticket=result['ticket']),expected=409)
