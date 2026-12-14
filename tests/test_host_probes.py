"""No user browser, account, or public network required."""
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
from vmsetup import acceptance, browser_probe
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
                for path,body in [('/begin',{}),('/result',dict(ice='empty',ip=''))]:
                    with closing(HTTPConnection(target.netloc,timeout=3)) as conn:
                        conn.request('POST',path,json.dumps(body),{'Origin':'http://'+target.netloc,
                                     'X-Probe':target.fragment,'Content-Type':'application/json'})
                        calls.append(conn.getresponse().status)
            self.sender=Thread(target=submit)
            self.sender.start()
        with patch.object(runtime,'user_processes',return_value=[]), \
                patch.object(runtime,'chrome_processes',return_value=[]) as processes, \
                patch.object(runtime,'chrome_running',return_value='matching'), \
                patch.object(browser_probe,'peer',return_value=True), \
                patch('subprocess.run',side_effect=AssertionError):
            self.assertEqual(browser_probe.measure(host,'test',1234,guide),(None,'unknown'))
            processes.return_value=[(42,[])]
            self.assertEqual(browser_probe.measure(host,'test',1234,guide),(None,'empty'))
            self.sender.join(5)
            self.assertEqual(calls,[200,200])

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
    def test_browser_script(self):
        harness = """
const script=require("fs").readFileSync(0,"utf8");
const vm=require("vm");
(async()=>{
  let results=[];
  for(const mode of ['empty','mdns','exposed','timeout','stun_error','init_error','negotiation_error']) {
    let result, timeout;
    class RTC {
      constructor(){if(mode==='init_error')throw Error()}
      createDataChannel(){}
      createOffer(){return mode==='negotiation_error'?Promise.reject(Error()):Promise.resolve({})}
      setLocalDescription(){
        if(mode==='timeout'){timeout();return}
        if(mode==='stun_error')this.onicecandidateerror({});
        if(['mdns','exposed'].includes(mode))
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
        self.assertEqual(set(json.loads(result.stdout)),set(browser_probe.ICE))


class NYEvidence(HostCase):
    def setUp(self):
        super().setUp()
        self.original()
        self.chrome=self.mock(patch.object(runtime,'chrome_running',return_value='matching'))
        self.mock(patch.object(runtime,'user_processes',return_value=[]))
        self.subject=dict(kind='host',name='ny',phase='before')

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
        self.assertEqual(next(r['state'] for r in data['items'] if r['title']=='命令环境隔离'),'manual')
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
            return host.data()[4],'empty'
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
        self.sample=self.mock(patch.object(browser_probe,'measure',return_value=(None,'empty')))
        runtime.ipv6_probe.return_value='handshake_eof'

    def active(self):
        report=self.post('accept/read',self.subject)
        return self.post('accept/test',dict(self.subject,ticket=report['ticket'],confirmed=True))

    def detail(self):
        return self.post('local/verify',{'name':self.subject['name'],'confirmed':True})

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
        self.assertIn('未做对照',self.detail()['ipv6Probe'])
        self.network['ipv6']=False
        self.effective()
        for route in ('found','unknown'):
            acceptance.local_route.return_value=route
            self.assertEqual(self.active()['items'][-3]['state'],'unknown')
        acceptance.local_route.return_value='absent'
        for dns in ({'ipv6':True},{}):
            self.network['dns']=dns
            self.effective()
            self.assertEqual(self.active()['items'][-3]['state'],'unknown')
        self.network['dns']={'ipv6':False}
        self.effective()
        with patch.object(runtime,'check_proxy',side_effect=runtime.SetupError):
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
