"""All fixtures are local to a disposable HOME. Never contact the browser, a guest or the internet."""
import json
from contextlib import closing
from http.client import HTTPConnection
from types import SimpleNamespace
from threading import Thread
import time
import unittest
from unittest.mock import patch

from test_host_environments import HostCase
from test_vm_web import ConsoleTestCase, WebTests as _WebTests
from native import runtime
from vmsetup import browser_probe, checkup, acceptance

fake_vm = _WebTests.deploy
script = _WebTests.script
del _WebTests


class CheckTests(ConsoleTestCase):
    script = script

    def setUp(self):
        super().setUp()
        for stub in (patch.object(runtime,'user_processes',return_value=[]),
                     patch.object(runtime,'chrome_running',return_value='stopped')):
            stub.start()
            self.addCleanup(stub.stop)
        self.root.mkdir(mode=0o700,parents=True)
        self.source = self.home / '.claude/stats-cache.json'
        self.notes = self.home / '.claude/cache/changelog.md'

    def test_scan_releases_lock_but_excludes_writes(self):
        scan = checkup.scan
        def inspect(flags):
            acquired = []
            def probe():
                with self.server.lock:
                    acquired.append(self.server.busy())
            thread = Thread(target=probe)
            thread.start()
            thread.join(2)
            self.assertEqual(acquired, ["checkup"])
            return scan(flags)
        with patch.object(checkup, "scan", side_effect=inspect):
            self.post("checkup/scan")
        self.assertFalse(self.server.busy())

    def prepare(self, selected=('stats',)):
        scan = self.post('checkup/scan')
        return dict(scan=scan['scan'], action='cache',name='',selected=list(selected),backup='')

    def confirm(self, args, expected=200):
        preview = self.post('checkup/preview', args)
        return self.post('checkup/apply',dict(ticket=preview['ticket'],confirmed=True),expected=expected)

    def test_scan_no_home_side_effects_static_sources_and_private_names(self):
        self.server.terminal_flags = '10'
        (self.home/'.zshrc').write_text('export ANTHROPIC_API_KEY=do-not-return\n$(touch illegal)\n')
        (self.home/'.zprofile').symlink_to(self.home/'.zshrc')
        before = set(self.home.rglob('*'))
        data = self.post('checkup/scan')
        self.assertEqual(before,set(self.home.rglob('*')))
        self.assertFalse(data['managed'] or data['backups'] or data['caches'])
        items = {r['title']:r for r in data['items']}
        self.assertIn('2.1.332', items['Claude Code']['detail'])
        self.assertEqual(items['.zshrc']['state'],'found')
        self.assertEqual(items['.zprofile']['state'],'unknown')
        self.assertEqual(items['启动终端 · 代理变量']['state'],'found')
        self.assertEqual(items['系统钥匙串与旧登录']['state'],'manual')
        for fragment in ('do-not-return','ANTHROPIC_API_KEY',str(self.home)):
            self.assertNotIn(fragment,json.dumps(data))
        for route in ('checkup/scan','checkup/preview','checkup/apply','accept/read','accept/test','accept/current','accept/guide'):
            self.post(route,headers={'X-Panel-Write-Token':self.nonce},expected=403)

    def caches(self):
        self.notes.parent.mkdir(mode=0o700,parents=True)
        self.notes.write_bytes(b'notes')
        self.source.write_bytes(b'stats')

    def test_cleanup_restore_replay_and_preserve_user_data(self):
        self.caches()
        custom = self.home/'.claude/settings.json'
        custom.write_bytes(b'private')
        args = self.prepare()
        self.post('checkup/preview',{**args,'selected':['../settings.json']},expected=409)
        plan = self.post('checkup/preview',args)
        payload = {'ticket':plan['ticket'],'confirmed':True}
        self.post('checkup/apply',{**payload,'confirmed':False},expected=409)
        data = self.post('checkup/apply',payload)
        self.post('checkup/apply',payload,expected=409)
        self.assertFalse(self.source.exists())
        self.assertEqual(self.notes.read_bytes(),b'notes')
        self.assertEqual(custom.read_bytes(),b'private')
        folder = checkup.store_root()/data['backups'][0]['id']
        self.assertEqual(folder.stat().st_mode & 0o777,0o700)
        self.assertEqual((folder/'stats').read_bytes(),b'stats')
        undo = dict(scan=data['scan'],action='restore',name='',selected=[],backup=folder.name)
        self.source.write_bytes(b'new')
        self.post('checkup/preview',undo,expected=409)
        self.assertEqual(self.source.read_bytes(),b'new')
        self.source.unlink()
        self.assertFalse(self.confirm(undo)['backups'])
        self.assertEqual(self.source.read_bytes(),b'stats')

    def test_busy_foreign_drift_links_and_rollback(self):
        self.caches()
        args = self.prepare()
        with patch.object(runtime,'user_processes',return_value=[(3,'/tmp/claude')]):
            self.post('checkup/preview',args,expected=409)
        plan = self.post('checkup/preview',args)
        self.source.write_text('changed')
        self.post('checkup/apply',dict(ticket=plan['ticket'],confirmed=True),expected=409)
        self.source.chmod(0o666)
        self.assertNotIn('stats',[item['id'] for item in self.post('checkup/scan')['caches']])
        self.source.chmod(0o600)
        other = self.home/'other'
        self.source.rename(other)
        self.source.symlink_to(other)
        self.post('checkup/preview',args,expected=409)
        self.source.unlink()
        other.rename(self.source)
        real = checkup.move
        def fail(src,dst,expected):
            if src == self.notes:
                raise OSError
            real(src,dst,expected)
        with patch.object(checkup,'move',side_effect=fail):
            self.confirm(self.prepare(('stats','notes')),expected=409)
        self.assertEqual(self.source.read_text(),'changed')
        self.assertEqual(self.notes.read_text(),'notes')
        self.assertFalse(checkup.backups())

    def test_parallel_scan_and_cleanup_tickets(self):
        self.caches()
        first, second = self.prepare(), self.prepare()
        one = self.post('checkup/preview',first)
        two = self.post('checkup/preview',second)
        self.post('checkup/apply',dict(ticket=one['ticket'],confirmed=True))
        self.post('checkup/apply',dict(ticket=two['ticket'],confirmed=True),expected=409)

    def test_interrupted_move_can_be_recovered_after_restart(self):
        self.caches()
        args = self.prepare(('notes','stats'))
        data = self.server.tickets[args['scan']][2]
        request = ('cache','',args['selected'],'')
        plan = checkup.plan(data,*request)
        real = checkup.move
        def interrupt(*args):
            real(*args)
            raise KeyboardInterrupt
        with patch.object(checkup,'move',side_effect=interrupt), self.assertRaises(KeyboardInterrupt):
            checkup.apply(data,request,plan)
        scan = self.post('checkup/scan')
        self.assertTrue(scan['backups'][0]['pending'])
        self.confirm(dict(scan=scan['scan'],action='restore',name='',selected=[],backup=scan['backups'][0]['id']))
        self.assertEqual(self.notes.read_text(),'notes')

    def test_vm_never_start_and_reject_changed_evidence(self):
        state=fake_vm(self,'demo')
        subject=dict(kind='vm',name='demo',phase='before')
        with patch.object(acceptance.instances.Target,'vm_state',return_value='Stopped'), \
                patch('subprocess.run',side_effect=AssertionError):
            self.post('accept/read',subject,expected=409)
        checks={k:{'status':'pass'} for k in ('vm','firewall','dns_isolation','ipv6_isolation','mihomo.service',
                                             'tunnel_listener','tunnel_agent','host_proxy','clash_rules','clash_connections',
                                             'vm_agent','nftables.service','systemd-networkd.service','guest_tz')}
        self.script(state/'ctl.sh',"echo '"+json.dumps(dict(environment='demo',checks=checks))+"'")
        data=self.post('accept/read',subject)
        self.assertEqual(next(i for i in data['items'] if 'TUN' in i['title'])['state'],'na')
        body=dict(subject,ticket=data['ticket'],confirmed=True)
        self.post('accept/test',dict(body,phase='after'),expected=409)
        (state/'env.sh').touch()
        self.post('accept/test',body,expected=409)


    def test_vm_probe_requires_fresh_egress_before_firefox(self):
        state=fake_vm(self,'demo')
        subject=dict(kind='vm',name='demo',phase='before')
        checks={k:{'status':'pass'} for k in ('vm','firewall','dns_isolation','ipv6_isolation','mihomo.service',
                                             'tunnel_listener','tunnel_agent','host_proxy','clash_rules','clash_connections',
                                             'vm_agent','nftables.service','systemd-networkd.service','guest_tz')}
        self.script(state/'ctl.sh',"echo '"+json.dumps(dict(environment='demo',checks=checks))+"'")
        audit=state/'guest-firefox-audit.py'
        audit.write_text("""import json,sys
assert "--start-if-needed" in sys.argv
print(json.dumps(dict(status="ok",mode="stun",webrtc_state="stun_blocked_no_ip")))
""")
        data=self.post('accept/read',subject)
        result=self.post('accept/test',dict(subject,ticket=data['ticket'],confirmed=True))
        self.assertEqual([i['state'] for i in result['items'][-3:]],['unknown','untested','manual'])
        fixed=dict(ip='203.0.113.8',timezone='UTC')
        self.script(state/'open-claude-browser.sh',"echo '"+json.dumps(dict(status='pass',expected=fixed,actual=fixed))+"'")
        data=self.post('accept/read',subject)
        result=self.post('accept/test',dict(subject,ticket=data['ticket'],confirmed=True))
        self.assertEqual([i['state'] for i in result['items'][-3:]],['pass','unknown','manual'])
        self.assertNotIn(fixed['ip'],json.dumps(result))
        for rtc, udp, scope, signal, expected, text in (
            ("isolated","stun_retry_pattern","none","unknown","pass","本次隔离生效"),
            ("isolated","repeated_drop","none","unknown","unknown","无法确认"),
            ("isolated","inconclusive","none","unknown","unknown","无法确认"),
            ("complete_no_ip","unavailable","none","clear","observed","零候选"),
            ("complete_mdns_only","inconclusive","none","clear","observed","mDNS"),
            ("complete_no_ip","drift","none","clear","unknown","隔离规则"),
            ("stun_timeout_no_ip","inconclusive","none","unknown","unknown","超时"),
            ("probe_error","stun_retry_pattern","none","unknown","unknown","出错"),
            ("ip_exposed_incomplete","stun_retry_pattern","private_ip","unknown","fail","内网 IP"),
            ("ip_exposed","drift","public_ip","hit","fail","公网 IP"),
        ):
            sample = dict(status="ok", mode="stun", webrtc_state=rtc, udp_evidence=udp, webrtc_scope=scope,
                          signals=[dict(id="webrtcLeak", status=signal, raw=fixed["ip"])])
            audit.write_text('print(' + repr(json.dumps(sample)) + ')')
            data = self.post('accept/read',subject)
            self.assertEqual(data["items"][-2]["state"],"untested")
            result = self.post('accept/test',dict(subject,ticket=data['ticket'],confirmed=True))
            item = result["items"][-2]
            self.assertEqual(item["state"], expected)
            self.assertIn(text, item["detail"])
            self.assertNotIn(fixed["ip"], json.dumps(result))
        (state/'.vm-lifecycle.lock').write_text('2')
        self.post('accept/current',dict(subject,ticket=result['ticket']),expected=409)

    def test_cache_parent_swapped_and_scope_rejected(self):
        self.caches()
        plan=self.post('checkup/preview',self.prepare(('notes',)))
        other=self.home/'renamed'
        self.notes.parent.rename(other)
        self.notes.parent.symlink_to(other)
        self.post('checkup/apply',dict(ticket=plan['ticket'],confirmed=True),expected=409)
        self.assertEqual((other/'changelog.md').read_text(),'notes')
        self.assertFalse(checkup.backups())


class ProbeTests(unittest.TestCase):
    def test_socket_must_belong_to_selected_chrome(self):
        server=SimpleNamespace(server_port=12000,proxy=12001,profile='synthetic',identity=None)
        def collect(args,**kwargs):
            return SimpleNamespace(stdout='p8\nn127.0.0.1:12002->127.0.0.1:12000' if 'lsof' in args[0] else '8 4')
        with patch.object(runtime,'chrome_running',return_value='matching'), \
                patch.object(runtime,'user_processes',return_value=[]), \
                patch.object(runtime,'chrome_processes',return_value=[(4,[])]) as chrome, \
                patch.object(browser_probe,'birth',return_value=(7,1)) as born, patch('subprocess.run',side_effect=collect):
            self.assertTrue(browser_probe.peer(server,12002))
            self.assertFalse(browser_probe.peer(server,12003))
            born.return_value=(7,2)
            self.assertFalse(browser_probe.peer(server,12002))
            born.return_value=(7,1)
            chrome.return_value=[(5,[])]
            self.assertFalse(browser_probe.peer(server,12002))

    def test_callback_origin_sequence_and_credentials(self):
        with browser_probe.Probe(('127.0.0.1',0),browser_probe.Handler) as server, \
                patch.object(browser_probe,'peer',return_value=False) as peer:
            server.key,server.nonce='synthetic','nonce'
            server.started,server.result=False,None
            server.host=f'127.0.0.1:{server.server_port}'
            server.deadline=time.monotonic()+30
            thread=Thread(target=server.serve_forever,daemon=True)
            thread.start()
            server.identity=(42,(7,1))
            def post(path,body,key='synthetic',host=server.host):
                with closing(HTTPConnection(server.host,timeout=4)) as conn:
                    conn.request('POST',path,json.dumps(body),{'Origin':'http://'+host,
                                 'X-Probe':key,'Content-Type':'application/json'})
                    return conn.getresponse().status
            try:
                self.assertEqual(post('/begin',{}),403)
                peer.return_value=True
                self.assertEqual(post('/begin',{},host='other'),403)
                self.assertEqual(post('/begin',{},key='wrong'),403)
                self.assertEqual(post('/result',{}),403)
                self.assertEqual(post('/begin',{}),200)
                self.assertEqual(post('/begin',{}),403)
                self.assertEqual(post('/result',dict(ip='invalid',ice='empty',ipv6='unknown')),403)
                self.assertEqual(post('/result',dict(ip='',ice='complete')),400)
                self.assertIsNone(server.result)
                self.assertEqual(post('/result',dict(ip='203.0.113.10',ice='empty',ipv6='unknown')),200)
                self.assertEqual(server.result[1],'empty')
            finally:
                server.shutdown()
                thread.join()


class ResetTests(HostCase):
    def setUp(self):
        super().setUp()
        self.host = self.deploy('work')
        self.profile,self.account,*_ = self.host.data()
        self.mock(patch.object(runtime,'user_processes',return_value=[]))
        self.chrome=self.mock(patch.object(runtime,'chrome_running',return_value='stopped'))

    def reset(self):
        scan = self.post('checkup/scan')
        return dict(scan=scan['scan'], action='reset', name='work', selected=[], backup='')

    def test_reset_preserves_custom_and_can_undo(self):
        custom=self.account/'skills'
        custom.mkdir()
        protected=self.account/'settings.json'
        protected.write_bytes(b'private')
        (self.profile/'fixture').write_bytes(b'previous')
        request=self.reset()
        self.post('checkup/preview',dict(request,name='ny'),expected=409)
        self.chrome.return_value='matching'
        self.post('checkup/preview',request,expected=409)
        self.chrome.return_value='stopped'
        plan=self.post('checkup/preview',request)
        data=self.post('checkup/apply',dict(ticket=plan['ticket'],confirmed=True))
        self.assertTrue(custom.is_dir())
        self.assertEqual(protected.read_bytes(),b'private')
        self.assertTrue(runtime.webrtc(self.profile))
        self.assertFalse((self.profile/'fixture').exists())
        restore=self.post('checkup/preview',dict(scan=data['scan'],action='restore',name='',selected=[],backup=data['backups'][0]['id']))
        with self.server.lock:
            old = self.server.issue('accept', ('host', 'work'), None, True, None)
            other = self.server.issue('accept', ('host', 'other'), None, True, None)
        self.post('checkup/apply',dict(ticket=restore['ticket'],confirmed=True))
        self.assertNotIn(old, self.server.tickets)
        self.assertIn(other, self.server.tickets)
        self.assertEqual((self.profile/'fixture').read_bytes(),b'previous')

    def test_reset_recheck_rollback(self):
        before=(self.profile.stat().st_ino,self.account.stat().st_ino)
        plan=self.post('checkup/preview',self.reset())
        original=runtime.webrtc
        def postcheck(path, seed=False):
            if not seed and path == self.profile and path.stat().st_ino != before[0]:
                return False
            return original(path,seed=seed)
        with patch.object(runtime,'webrtc',side_effect=postcheck):
            self.post('checkup/apply',dict(ticket=plan['ticket'],confirmed=True),expected=409)
        self.assertEqual(before,(self.profile.stat().st_ino,self.account.stat().st_ino))

    def test_root_replacement_and_interrupted_reset(self):
        request=self.reset()
        previous=self.profile.with_name('old')
        self.profile.rename(previous)
        self.profile.mkdir(mode=0o700)
        runtime.webrtc(self.profile,seed=True)
        self.post('checkup/preview',request,expected=409)
        before=self.profile.stat().st_ino
        reset = self.reset()
        report=self.server.tickets[reset['scan']][2]
        args=('reset','work',[],'')
        plan=checkup.plan(report,*args)
        original=checkup.move
        def interrupt(src,*rest):
            original(src,*rest)
            if src == self.profile:
                raise KeyboardInterrupt
        with patch.object(checkup,'move',side_effect=interrupt), self.assertRaises(KeyboardInterrupt):
            checkup.apply(report,args,plan)
        self.assertFalse(self.profile.exists())
        scan=self.post('checkup/scan')
        restore=self.post('checkup/preview',dict(scan=scan['scan'],action='restore',name='',selected=[],backup=scan['backups'][0]['id']))
        self.post('checkup/apply',dict(ticket=restore['ticket'],confirmed=True))
        self.assertEqual(before,self.profile.stat().st_ino)

    def test_host_active_is_explicit_single_use_and_scoped(self):
        subject=dict(name='work',kind='host',phase='after')
        self.chrome.return_value='matching'
        def measure(host, profile, port, guide):
            self.assertEqual(profile,self.profile)
            return host.data()[4],'mdns','unknown',self.root_probe.return_value
        with patch.object(browser_probe,'measure',side_effect=measure) as probe:
            local=self.post('accept/read',subject)
            active=dict(subject,ticket=local['ticket'],confirmed=True)
            self.post('accept/test',dict(active,confirmed=False),expected=409)
            self.post('accept/test',dict(active,name='other'),expected=409)
            probe.assert_not_called()
            result=self.post('accept/test',active)
            self.assertEqual(result['items'][-1]['state'],'observed')
            self.assertEqual(result['items'][-2]['state'],'pass')
            self.post('accept/test',active,expected=409)
            probe.assert_called_once()
            self.chrome.return_value='stopped'
            self.post('accept/current',dict(subject,ticket=result['ticket']),expected=409)

    def test_host_listener_stops_without_browser_or_file_changes(self):
        self.chrome.return_value='matching'
        subject=dict(name='work',kind='host',phase='before')
        report=self.post('accept/read',subject)
        with patch.object(browser_probe,'measure',return_value=(self.host.data()[4],'mdns','unknown',self.root_probe.return_value)):
            online=self.post('accept/test',dict(subject,ticket=report['ticket'],confirmed=True))
        with patch.object(runtime,'check_socket',side_effect=runtime.SetupError), patch.object(runtime,'check_proxy') as probe:
            self.post('accept/current',dict(subject,ticket=online['ticket']),expected=409)
            failed=self.post('accept/read',subject)
            self.post('accept/current',dict(subject,ticket=failed['ticket']))
            probe.assert_not_called()

    def test_host_online_failure_revokes_earlier_success_only(self):
        self.chrome.return_value='matching'
        subject=dict(name='work',kind='host',phase='before')
        def online():
            ticket=self.post('accept/read',subject)['ticket']
            return self.post('accept/test',dict(subject,ticket=ticket,confirmed=True))
        for path in ('local/verify','accept/test'):
            with patch.object(browser_probe,'measure',return_value=(self.host.data()[4],'mdns','unknown',self.root_probe.return_value)):
                old=online()
            self.assertEqual(old['items'][-2]['state'],'pass')
            current=dict(subject,ticket=old['ticket'])
            self.post('local/verify',dict(name='work'))
            self.post('accept/current',current)
            with patch.object(runtime,'check_proxy',side_effect=runtime.SetupError):
                if path=='local/verify':
                    self.assertFalse(self.post(path,dict(name='work',confirmed=True))['online'])
                else:
                    with patch.object(acceptance.network_probe, 'host_ipv4', return_value=('pass',False,False)):
                        failed=online()
                    self.assertEqual(failed['items'][-5]['state'],'fail')
                    self.post('accept/current',dict(subject,ticket=failed['ticket']))
            self.post('accept/current',current,expected=409)

    def test_host_mismatch_and_unknown_ice_never_pass(self):
        self.chrome.return_value='matching'
        subject=dict(name='work',kind='host',phase='before')
        report=self.post('accept/read',subject)
        with patch.object(browser_probe,'measure',return_value=('different','invalid','unknown',self.root_probe.return_value)):
            result=self.post('accept/test',dict(subject,ticket=report['ticket'],confirmed=True))
        self.assertEqual([i['state'] for i in result['items'][-2:]],['fail','unknown'])
        (self.profile/'Default/Preferences').touch()
        self.post('accept/current',dict(subject,ticket=result['ticket']),expected=409)
