"""Offline regressions for the deployment and console audit."""
import io
import json
import subprocess
from contextlib import redirect_stdout
import os
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from native import runtime
from vmsetup import acceptance, engine, guest, maintenance, network, web, SetupError
from test_vm_guest import request
import test_vm_web as fixture
from test_vm_web import ConsoleTestCase, request_body


class AuditTests(ConsoleTestCase):
    deploy = fixture.WebTests.deploy
    script = fixture.WebTests.script

    def vm_checks(self):
        root = self.deploy('demo', ready=True)
        checks = {k:dict(status='pass') for k in (*guest.REQUIRED_STATUS, 'clash_connections', 'orca')}
        checks['vm']['value'] = 'Running'
        source = root / 'checks.json'
        self.script(root / 'ctl.sh', f"""
case "$*" in
    "status --json") cat '{source}' ;;
    "ready --json") echo '{json.dumps(fixture.ready_report(True))}' ;;
    *) exit 2 ;;
esac""")
        def update(**change):
            source.write_text(json.dumps(dict(environment='demo', checks={**checks, **change})))
        update()
        return update

    def test_vm_acceptance_and_ready_share_current_evidence(self):
        update = self.vm_checks()
        subject = dict(kind='vm', name='demo', phase='before')
        target = dict(env='demo')
        for key in ('clash_rules','clash_connections','host_proxy','tunnel_agent','guest_tz','orca'):
            with self.subTest(key=key):
                update()
                self.assertEqual(self.post('ready', target)['pairing'], 'ready')
                ticket = self.post('accept/read',subject)['ticket']
                update(**{key:dict(status='fail')})
                self.post('accept/current',dict(subject,ticket=ticket),expected=409)
                self.assertEqual(self.post('panel/summary',target)['pairing'],'unverified')
                report = self.post('accept/read',subject)
                self.assertIn('fail', [r['state'] for r in report['items']])
                if key not in ('guest_tz','orca'):
                    self.post('accept/test',dict(subject,ticket=report['ticket'],confirmed=True),expected=409)
        for key in ('clash_rules','clash_connections'):
            update(**{key:dict(status='pass',fingerprint='initial')})
            ticket = self.post('accept/read',subject)['ticket']
            update(**{key:dict(status='pass',fingerprint='changed')})
            self.post('accept/current',dict(subject,ticket=ticket),expected=409)

    def test_idle_first_hop_and_unpaired_are_not_network_failures(self):
        update = self.vm_checks()
        subject = dict(kind='vm', name='demo', phase='after')
        for value in (None, False, '0', 1):
            update(clash_connections=dict(status='not_run', value=value))
            report = self.post('accept/read',subject)
            self.assertIn('unknown',[r['state'] for r in report['items'] if '活动连接' in r['title']])
            self.post('accept/test',dict(subject,ticket=report['ticket'],confirmed=True),expected=409)
        update(clash_connections=dict(status='not_run',value=0))
        report = self.post('accept/read',subject)
        self.assertIn('未观测',str(report['items']))
        update()
        self.post('accept/test',dict(subject,ticket=report['ticket'],confirmed=True))
        update(orca=dict(status='fail',value='unpaired'))
        report = self.post('accept/read',subject)
        self.assertIn('manual',[r['state'] for r in report['items'] if '配对' in r['title']])
        self.post('accept/test',dict(subject,ticket=report['ticket'],confirmed=True))

    def test_detail_invalidates_cached_and_inflight_ready(self):
        update = self.vm_checks()
        target = dict(env='demo')
        for key in (*guest.REQUIRED_STATUS, 'orca', 'claude_binary', 'clash_connections'):
            self.assertEqual(self.post('ready',target)['pairing'],'ready')
            update(**{key:dict(status='fail')})
            self.post('panel/status',target)
            self.assertEqual(self.post('instances')['instances'][0]['pairing'],'unverified',key)
        self.post('ready',target)
        for live in (dict(status='not_run',value=0),dict(status='pass')):
            update(clash_connections=live)
            self.post('panel/status',target)
            self.assertEqual(self.post('panel/summary',target)['pairing'],'ready')
        entered, release = threading.Event(), threading.Event()
        real = guest.readiness_result
        def delayed(*args):
            entered.set()
            release.wait(3)
            return real(*args)
        with patch.object(guest,'readiness_result',side_effect=delayed), ThreadPoolExecutor(1) as pool:
            late = pool.submit(self.post,'ready',target)
            try:
                self.assertTrue(entered.wait(2))
                update(orca=dict(status='fail'))
                self.post('panel/status',target)
            finally:
                release.set()
            self.assertEqual(late.result()['pairing'],'unverified')

    def test_egress_conflicts_revoke_ready_and_late_results(self):
        self.vm_checks()
        target = dict(env='demo')
        subject = dict(kind='vm', name='demo', phase='before')
        sample = dict(status='fail', actual=dict(ip='192.0.2.1'), expected=dict(ip='192.0.2.2'))
        self.script(self.root/'demo-vm/open-claude-browser.sh', f"echo '{json.dumps(sample)}'")
        for path in ('panel/egress', 'panel/egress/auto', 'accept/test'):
            with self.subTest(path=path):
                self.assertEqual(self.post('ready', target)['pairing'], 'ready')
                if path == 'accept/test':
                    report = self.post(path, dict(subject, ticket=self.post('accept/read', subject)['ticket'], confirmed=True))
                    self.assertEqual(report['items'][-3]['state'], 'fail')
                    self.post('accept/current', dict(subject, ticket=report['ticket']))
                else:
                    self.assertEqual(self.post(path, target)['status'], 'fail')
                self.assertEqual(self.post('panel/summary', target)['pairing'], 'unverified')
        def conflict(*args):
            self.post('panel/egress', target)
            return 'ready'
        with patch.object(guest, 'readiness_result', side_effect=conflict):
            self.assertEqual(self.post('ready', target)['pairing'], 'unverified')
        self.assertEqual(self.post('ready', target)['pairing'], 'ready')

    def test_automatic_probe_rechecks_current_route_before_request(self):
        update = self.vm_checks()
        target = dict(env='demo')
        subject = dict(kind='vm', name='demo', phase='before')
        marker = self.home/'sampled'
        self.script(self.root/'demo-vm/open-claude-browser.sh', f"touch '{marker}'; echo '{{}}'")
        (self.root/'demo-vm/guest-firefox-audit.py').write_text(f"""
import sys
from pathlib import Path
if 'stun' in sys.argv or '--start-if-needed' in sys.argv:
    Path({str(marker)!r}).touch()
print('{{}}')
""")
        for key in ('clash_rules','firewall','host_proxy','dns_isolation','clash_connections',
                    'ipv6_isolation','mihomo.service','tunnel_agent','tunnel_listener','guest_tz',
                    'vm_agent','systemd-networkd.service','nftables.service'):
            update(**{key:dict(status='fail')})
            self.post('panel/egress/auto', target, expected=409)
            self.assertEqual(self.post('panel/firefox-audit-stun', target, expected=409)['error'], 'isolation_unverified')
            ticket = self.post('accept/read', subject)['ticket']
            self.post('accept/test', dict(subject,ticket=ticket,confirmed=True), expected=409)
            self.assertFalse(marker.exists(),key)
        update(firewall={})
        self.post('panel/firefox-audit-stun', target, expected=409)
        self.post('panel/firefox-audit', target)
        self.assertFalse(marker.exists())
        update()
        source = self.root/'demo-vm/checks.json'
        source.write_text(json.dumps(dict(json.loads(source.read_text()),environment='other')))
        self.post('panel/firefox-audit-stun', target, expected=409)
        self.assertFalse(marker.exists())
        self.post('panel/egress',target)
        self.assertTrue(marker.exists())
        marker.unlink()
        update(clash_connections=dict(status='not_run',value=0))
        self.post('panel/egress/auto',target)
        self.assertTrue(marker.exists())
        marker.unlink()
        self.post('panel/egress/auto/off',target)
        self.post('panel/firefox-audit-stun',target)
        self.assertTrue(marker.exists())

    def test_firefox_exposure_and_ready_mismatch_revoke_online_reports(self):
        self.vm_checks()
        root = self.root/'demo-vm'
        target = dict(env='demo')
        subject = dict(kind='vm',name='demo',phase='before')
        fixed = dict(ip='192.0.2.2',timezone='UTC')
        self.script(root/'open-claude-browser.sh', "echo '" + json.dumps(dict(
            status='pass',expected=fixed,actual=fixed)) + "'")
        (root/'guest-firefox-audit.py').write_text("""
import sys,json
from pathlib import Path
hit = Path(__file__).with_name('exposure').exists()
print(json.dumps(dict(status='ok', mode=sys.argv[2], webrtc_state='ip_exposed' if hit else 'isolated',
    udp_evidence='stun_retry_pattern', webrtc_scope='public_ip' if hit else 'none',
    signals=[dict(id='webrtcLeak', status='hit' if hit else 'unknown')])))
""")
        hit = root/'exposure'
        def online(state='pass', code=200):
            ticket = self.post('accept/read',subject)['ticket']
            report = self.post('accept/test',dict(subject,ticket=ticket,confirmed=True),expected=code)
            if code == 200:
                self.assertEqual(report['items'][-2]['state'],state)
                return dict(subject,ticket=report['ticket'])

        for path in ('panel/firefox-audit-stun','panel/firefox-audit','accept/test'):
            old = online()
            hit.touch()
            if path == 'accept/test':
                self.post('accept/current',online('fail'))
            else:
                self.assertEqual(self.post(path,target)['webrtc']['state'],'fail')
            self.post('accept/current',old,expected=409)
            hit.unlink()

        original = acceptance.vm_report
        def delayed(*args):
            result = original(*args)
            if args[3]:
                hit.touch()
                self.post('panel/firefox-audit-stun',target)
                hit.unlink()
            return result
        with patch.object(acceptance,'vm_report',side_effect=delayed):
            online(code=409)

        ready = root/'ready.json'
        self.script(root/'ctl.sh', f"""
case "$*" in
    "status --json") cat '{root}/checks.json' ;;
    "ready --json") cat '{ready}'; exit 1 ;;
    *) exit 2 ;;
esac""")
        old = online()
        for status in ('skipped','unknown','fail'):
            record = fixture.ready_report(False)
            if status != 'skipped':
                reason = 'egress_mismatch' if status == 'fail' else 'egress_failed'
                record.update(blockers=[reason],egress=dict(status=status,reason=reason,checked=True,expected_matched=False))
            ready.write_text(json.dumps(record))
            self.post('ready', target)
            self.post('accept/current',old,expected=409 if status=='fail' else 200)

    def test_transient_isolation_failure_revokes_only_earlier_evidence(self):
        update = self.vm_checks()
        subject = dict(kind='vm', name='demo', phase='before')
        self.script(self.root/'demo-vm/open-claude-browser.sh', """echo '{"status":"pass","actual":{"ip":"192.0.2.2","timezone":"UTC"},"expected":{"ip":"192.0.2.2","timezone":"UTC"}}'""")
        (self.root/'demo-vm/guest-firefox-audit.py').write_text("print('{}')")
        report = self.post('accept/read', subject)
        ticket = self.post('accept/test', dict(subject, ticket=report['ticket'], confirmed=True))['ticket']
        update(clash_connections=dict(status='not_run',value=0))
        self.post('panel/status',dict(env='demo'))
        self.post('accept/current',dict(subject,ticket=ticket))
        update(firewall=dict(status='fail'))
        self.post('panel/status',dict(env='demo'))
        update()
        self.post('accept/current',dict(subject,ticket=ticket),expected=409)
        update(firewall=dict(status='fail'))
        failed = self.post('accept/read',subject)
        self.post('panel/status',dict(env='demo'))
        self.post('accept/current',dict(subject,ticket=failed['ticket']))

        update()
        report = self.post('accept/read',subject)
        original = acceptance.vm_report
        def transient(*args):
            result = original(*args)
            update(firewall=dict(status='fail'))
            self.post('panel/status',dict(env='demo'))
            update()
            return result
        with patch.object(acceptance, 'vm_report', side_effect=transient):
            self.post('accept/test',dict(subject,ticket=report['ticket'],confirmed=True),expected=409)

    def test_missing_and_failed_installation_checks_are_visible(self):
        update = self.vm_checks()
        for key, title in [('vm_agent','VM 启动服务'),('nftables.service','nftables 服务'),
                           ('systemd-networkd.service','systemd-networkd 服务'),('guest_locale','客机语言环境'),
                           ('systemd_hardening','systemd 服务加固'),('orca_usage','Orca 用量设置')]:
            for state in ('unknown','fail'):
                update(**{key:dict(status='fail')})
                if state == 'unknown':
                    path = self.root/'demo-vm/checks.json'
                    data = json.loads(path.read_text())
                    del data['checks'][key]
                    path.write_text(json.dumps(data))
                result = self.post('accept/read', dict(kind='vm', name='demo', phase='before'))
                self.assertEqual(next(i['state'] for i in result['items'] if i['title']==title),state,key)

        update(dns_isolation=dict(status='fail'), ipv6_isolation={})
        result = self.post('accept/read', dict(kind='vm', name='demo', phase='before'))
        self.assertIn('DNS 隔离未通过。IPv6 隔离无法确认', str(result))

    def test_corrupt_task_is_visible_and_cli_continues(self):
        import launcher
        self.deploy('zulu')
        self.server.engine = engine
        directory = engine._directory('broken', create=True)
        (directory/'status.json').write_text('{')
        (directory/'status.json').chmod(0o600)
        self.assertTrue(self.post('status',dict(env='broken'))['record_error'])
        (directory/'status.json').chmod(0o644)
        self.assertTrue(self.post('instances')['instances'][0]['record_error'])
        (directory/'status.json').chmod(0o600)
        rows = self.post('instances')['instances']
        self.assertEqual([i['env'] for i in rows], ['broken','zulu'])
        self.assertTrue(rows[0]['record_error'])
        self.assertFalse(rows[0]['deployed'])
        output = io.StringIO()
        with patch.object(launcher.hosts.envs,'discover',return_value=[]), redirect_stdout(output):
            launcher.status()
        self.assertIn('broken 无可用入口 部署记录无法读取',output.getvalue())
        self.assertIn('zulu Running idle',output.getvalue())
        for total, step in [('complete','failed'),('failed','pending'),('running','failed'),
                            ('action_required','running'),('idle','complete')]:
            progress = engine._progress('broken', total)
            progress['steps'][0]['state'] = step
            engine._write_progress(directory, progress)
            with self.assertRaises(SetupError):
                engine.status('broken')
            self.assertTrue(self.post('instances')['instances'][0]['record_error'])

    def test_managed_mount_boundaries(self):
        account = runtime.isolated_paths(self.home, 'test')[1]
        project = self.home / 'safe'
        project.mkdir()
        real = project / 'data'
        (real / 'projects').mkdir(parents=True)
        account.symlink_to(real)
        alias = self.home / 'alias'
        alias.symlink_to(account)
        for path in (account, alias, real, real / 'projects', project):
            with self.subTest(path=path.name), self.assertRaises(SetupError):
                engine._validated(request(mounts=[str(path)]))
        account.unlink()
        self.assertEqual(engine._validated(request(mounts=[str(project)]))['mounts'], [str(project)])

    def test_orca_collection_to_installation(self):
        source = (Path(__file__).resolve().parents[1] / 'host/ctl.sh').read_text()
        function = source[source.index('orca_status() {'):source.index('status_line() {')]
        cli = self.home / 'fake-orca'
        self.script(cli, 'echo "$response"; exit "$code"')
        directory = self.deploy('demo')
        config = dict.fromkeys(web.panel.READY_CONFIG, 'demo')
        config.update(LIMA_HOME=str(self.home), GUEST_UID='1000', HOST_PROXY_PORT='1001', VM_TUNNEL_PORT='1002',
                      EGRESS_IP='192.0.2.1', EGRESS_TZ='UTC')
        pre = ''.join(f'check\t{k}\tpass\tok\t\n' for k in ('vm', 'vm_agent', 'host_proxy', 'tunnel_agent'))
        message = 'Unknown Orca server in --environment demo: no paired Orca server is named or has id demo.'
        missing = dict(ok=False, error=dict(code='invalid_argument', message=message,
                       data=dict(knownEnvironments=['hidden'], knownSshTargets=['hidden'])))
        disconnected = dict(ok=True, result=dict(runtime=dict(state='ready', connectionState='disconnected', reachable=False)))
        for response, rc, reason in (
            (missing, 1, 'orca_unpaired'), (disconnected, 0, 'orca_fail'),
            (dict(missing, error=dict(missing['error'], message=message.replace('demo', 'other'))), 1, 'orca_unknown'),
            (dict(missing, error=dict(missing['error'], code='timeout')), 1, 'orca_unknown'),
            (missing, 0, 'orca_unknown'), (dict(ok=False), 1, 'orca_unknown'),
        ):
            with self.subTest(reason=reason, rc=rc):
                raw = subprocess.run(['/bin/sh', '-c', function + 'orca_status'], capture_output=True, text=True,
                                     env=dict(status_format='records', orca_cli=str(cli), orca_env='demo',
                                              response=json.dumps(response), code=str(rc)))
                self.assertEqual(raw.returncode, 1)
                self.assertNotIn('hidden', raw.stdout)
                host = (raw.returncode, pre + raw.stdout)
                output = io.StringIO()
                with patch.object(web.panel, 'run_readiness_collector',
                                  side_effect=[(0, '\0'.join(config.values()) + '\0'), host]), redirect_stdout(output):
                    self.assertEqual(web.panel.report_readiness(directory, True), 1)
                report = json.loads(output.getvalue())
                self.assertEqual(report['blockers'], [reason])
                self.assertFalse(report['ready'])
                self.assertNotIn('hidden', output.getvalue())
                checks = {k: {'status':'pass'} for k in guest.REQUIRED_STATUS}
                checks.update(web.panel.parse_check_records(raw.stdout.splitlines()), clash_connections={'status':'pass'})
                status = SimpleNamespace(stdout=json.dumps(dict(environment='demo', checks=checks)), returncode=0)
                ready = SimpleNamespace(stdout=output.getvalue(), returncode=1)
                if reason == 'orca_unpaired':
                    self.assertEqual(guest.diagnostics('demo', status, ready), 'pending')
                else:
                    with self.assertRaises(SetupError):
                        guest.diagnostics('demo', status, ready)

    def test_diagnostics_require_complete_evidence(self):
        checks = {key: {'status':'pass'} for key in guest.REQUIRED_STATUS}
        checks['clash_connections'] = {'status':'not_run','value':0}
        checks['orca'] = {'status':'fail', 'value':'unpaired'}
        status = dict(environment='demo', checks=checks)
        ready = fixture.ready_report(False)
        ready_checks = ready['checks']
        self.assertEqual(set(ready_checks), set(checks) | {'claude_binary'})
        def result(data):
            return SimpleNamespace(stdout=json.dumps(data), returncode=1)
        def verify():
            return guest.diagnostics('demo', result(status), result(ready))
        self.assertEqual(verify(), 'pending')
        checks['orca']['value'] = 'ready / disconnected'
        with self.assertRaises(SetupError):
            verify()
        checks['orca']['value'] = 'unpaired'
        for value in ('unknown','fail','not_run'):
            checks['systemd_hardening']['status'] = value
            with self.assertRaises(SetupError):
                verify()
        checks['systemd_hardening']['status'] = 'pass'
        ready_checks['firewall'] = 'unknown'
        with self.assertRaises(SetupError):
            verify()
        ready_checks['firewall'] = 'skipped'
        ready['blockers'].append('lifecycle_stale')
        with self.assertRaises(SetupError):
            verify()
        checks['orca'] = {'status':'pass', 'value':'ready / connected'}
        ready = fixture.ready_report(True)
        ready['checks']['clash_connections'] = 'not_run'
        certified = SimpleNamespace(stdout=json.dumps(ready), returncode=0)
        self.assertEqual(guest.diagnostics('demo', result(status), certified), 'ready')
        del checks['claude_env_hygiene']
        with self.assertRaises(SetupError):
            guest.diagnostics('demo', result(status), certified)
        with self.assertRaises(SetupError):
            engine._record_verification({}, {})

    def test_progress_unreadable_preserves_stop_and_lock(self):
        self.deploy('demo')
        self.server.engine = engine
        directory = engine._directory('demo', create=True)
        path = directory / 'status.json'
        path.write_text('{')
        path.chmod(0o600)
        self.assertTrue(self.post('instances')['instances'][0]['record_error'])
        status = self.post('panel/status', {'env':'demo'})
        self.assertTrue(status.get('record_error'))
        self.assertFalse(status['panel']['auto_egress'])
        for endpoint in ('panel/vm/start', 'panel/egress', 'panel/firefox-audit', 'ready'):
            self.post(endpoint, {'env':'demo'}, expected=409)
        self.post('accept/read', dict(kind='vm', name='demo', phase='before'), expected=409)
        with engine._instance_lock(directory, create=True):
            self.post('panel/vm/stop', {'env':'demo'}, expected=409)
        self.post('panel/vm/stop', {'env':'demo'}, expected=202)
        self.assertEqual(path.read_text(), '{')
        path.write_text(json.dumps(dict(engine._progress('demo'), version=99)))
        with self.assertRaises(SetupError):
            engine.status('demo')

    def test_untrusted_task_directory_and_lock_are_visible_but_never_opened(self):
        self.deploy('demo')
        self.server.engine = engine
        target = dict(env='demo')
        folders = [engine._directory(name, create=True) for name in ('demo','unfinished')]
        for directory in folders:
            engine._write_progress(directory, engine._progress(directory.name,'running'))
            directory.chmod(0o755)
        for cause in ('部署目录','run.lock'):
            with patch.object(engine,'_read_progress',side_effect=AssertionError) as read:
                rows = self.post('instances')['instances']
                self.assertEqual([row['env'] for row in rows],['demo','unfinished'])
                for row in rows:
                    self.assertTrue(row['control_blocked'])
                    self.assertIn(cause,row['error'])
                for path in ('panel/vm/stop','panel/summary','panel/status'):
                    error = self.post(path,target,expected=503)
                    self.assertIn(cause,error['error'])
                    self.assertTrue(error['control_blocked'])
                read.assert_not_called()
            for directory in folders:
                directory.chmod(0o700)
                if cause == '部署目录':
                    (directory/'run.lock').symlink_to(directory/'status.json')
                else:
                    (directory/'run.lock').unlink()
        self.assertEqual(self.post('panel/summary',target)['vm'],'Running')

    def test_ready_rejects_partial_or_contradictory_reports(self):
        root = self.deploy('demo')
        good = fixture.ready_report(True)
        for change in (dict(checks=None), dict(egress={}), dict(blockers=['orca_fail']),
                       dict(checks={k:v for k,v in good['checks'].items() if k != 'vm_agent'}),
                       dict(checks=dict(good['checks'], firewall='fail')),
                       dict(checks=dict(good['checks'], claude_binary='skipped')),
                       dict(egress=dict(good['egress'], expected_matched=False)),
                       dict(egress=dict(good['egress'], reason='egress_mismatch'))):
            with self.subTest(change=change):
                report = dict(good, **change)
                self.script(root / 'ctl.sh', f"echo '{json.dumps(report)}'")
                self.assertEqual(self.post('ready', {'env':'demo'})['pairing'], 'failed')
                self.assertNotEqual(self.post('panel/summary', {'env':'demo'})['pairing'], 'ready')

    def test_configuration_and_time_invalidate_ready(self):
        root = self.deploy('demo', ready=True)
        body = {'env':'demo'}
        for path in ('env.sh','ctl.sh','status-panel.py'):
            self.assertEqual(self.post('ready', body)['pairing'], 'ready')
            self.assertTrue(self.post('panel/summary', body)['checked_at'])
            with (root / path).open('a') as out:
                out.write('# edit\n')
            self.assertEqual(self.post('instances')['instances'][0]['pairing'], 'unverified')
        self.post('ready', body)
        with patch.object(web.time, 'monotonic', return_value=time.monotonic()+1000):
            self.assertEqual(self.server.list_instances()['instances'][0]['pairing'], 'unverified')

    def test_landing_rejected_before_publication(self):
        with self.assertRaises(SetupError):
            network.validate_landing(dict(request()['landing'],type='ss',cipher='2022-blake3-aes-256-gcm'))
        with patch.object(network.clash, 'offline_validate', side_effect=network.clash.SetupError('hidden')), \
                patch.object(network,'ensure_first_hop') as publish, patch.object(guest,'prepare') as prepare, \
                patch.object(engine,'_select'), patch.object(network,'preview') as preview:
            preview.return_value = dict(port=8900, requires_maintenance=False, first_hop_sha256='a'*64)
            result = engine.run(request())
            self.assertNotIn('hidden',str(result))
            self.assertEqual(result['steps'][1]['state'], 'action_required')
            publish.assert_not_called()
            prepare.assert_not_called()

    def test_rendered_landing_with_real_core(self):
        core = os.environ.get('ASVM_TEST_MIHOMO')
        if not core:
            self.skipTest('set ASVM_TEST_MIHOMO to run the offline candidate')
        with patch.object(network.clash, 'installed_mihomo', return_value=Path(core)):
            ctx = guest._context(request(), 8900)
            guest.offline_landing(ctx)
            ctx['landing'].update(type='ss', cipher='2022-blake3-aes-256-gcm')
            with self.assertRaises(SetupError):
                guest.offline_landing(ctx)

    def test_firefox_session_states(self):
        self.deploy('demo')
        target = web.instances.discover()[0]['demo']
        for value, expected in [('active','active'),('inactive','inactive'),('unavailable','unknown')]:
            checks = web.panel.parse_check_records(['check\tbrowser\tinfo\t'+value+'\t'])
            data = dict(environment='demo', panel=dict(generation=0), checks=checks)
            ctl = SimpleNamespace(dispatch=lambda *a, **k: (200,data))
            rows, _ = acceptance.vm_report('demo',target,ctl,False)
            self.assertEqual(rows[5]['state'], expected)

    def test_maintenance_slow_io_and_failure_release(self):
        entered, release = threading.Event(), threading.Event()
        def slow(*args):
            entered.set()
            release.wait(3)
            return (['update'], None)
        with ThreadPoolExecutor(2) as pool, patch.object(maintenance,'preview',side_effect=slow):
            preview = pool.submit(self.post,'maintenance/preview',dict(kind='project',name='',remove=False))
            try:
                self.assertTrue(entered.wait(2))
                pool.submit(self.post,'instances').result(timeout=1)
            finally:
                release.set()
            confirmation = dict(ticket=preview.result()['ticket'],confirmed=True)
            with patch.object(maintenance,'apply',side_effect=RuntimeError):
                self.post('maintenance/apply',confirmation,expected=409)
                self.assertFalse(self.server.busy())

    def test_apply_does_not_hold_global_lock(self):
        self.deploy('demo')
        entered, release = threading.Event(), threading.Event()
        def slow(*args):
            entered.set()
            release.wait(3)
            raise RuntimeError
        with patch.object(maintenance, 'preview', return_value=(['update'],None)):
            ticket = self.post('maintenance/preview',dict(kind='project',name='',remove=False))['ticket']
        body = dict(ticket=ticket,confirmed=True)
        with ThreadPoolExecutor(2) as pool, patch.object(maintenance,'apply',side_effect=slow) as apply:
            task = pool.submit(self.post,'maintenance/apply',body,expected=409)
            try:
                self.assertTrue(entered.wait(2))
                self.assertTrue(pool.submit(self.post,'instances').result(timeout=1)['instances'])
                target = {'env':'demo'}
                self.assertEqual(pool.submit(self.post,'panel/summary',target).result(timeout=1)['vm'],'Running')
                pool.submit(self.post,'panel/vm/stop',target,expected=409).result(timeout=1)
                pool.submit(self.post,'maintenance/apply',body,expected=409).result(timeout=1)
                apply.assert_called_once()
            finally:
                release.set()
            task.result()
            self.assertFalse(self.server.busy())

    def test_parallel_evidence_and_previews(self):
        subject = dict(kind='host',name='first',phase='before')
        with patch.object(acceptance,'host_report',return_value=[]), patch.object(acceptance,'context',return_value=(1,)):
            ticket = self.post('accept/read',subject)['ticket']
            self.post('accept/read',dict(subject,name='second'))
            self.post('accept/current',dict(subject,ticket=ticket))
        a, b = [self.post('preview',request_body())['ticket'] for _ in range(2)]
        self.post('preview/cancel',dict(ticket=b))
        self.post('run',dict(ticket=b,maintenance=True),expected=409)
        self.post('run',dict(ticket=a,maintenance=True),expected=202)

    def test_ticket_limit_shutdown_and_incomplete_plan(self):
        plan = self.engine.preview(request_body())
        with patch.object(self.engine, 'preview', return_value=dict(plan,mounts=[])):
            self.post('preview',request_body(),expected=422)
        self.assertFalse(self.server.tickets)
        with self.server.lock:
            first = self.server.issue('vm',request_body(),plan)
            for _ in range(32):
                self.server.issue('vm',request_body(),plan)
            self.assertNotIn(first,self.server.tickets)
            self.assertEqual(len(self.server.tickets),32)
        self.server.shutdown()
        self.server.server_close()
        self.assertFalse(self.server.tickets)

    def test_long_preview_and_idle_expiry(self):
        body = dict(request_body(), mounts=['/tmp/'+str(i)+'x'*230 for i in range(28)])
        with patch.object(web,'PREVIEW_TTL',0.1):
            plan = self.post('preview',body)
        self.assertEqual(plan['mounts'],body['mounts'])
        self.assertEqual(len(plan['ports']),3)
        time.sleep(0.3)
        self.assertFalse(self.server.tickets)
        self.post('run',dict(ticket=plan['ticket'],maintenance=True),expected=409)
