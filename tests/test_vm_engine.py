"""Isolated tests for the shared VM deployment gates and progress."""

from contextlib import ExitStack
import json
from hashlib import sha256
import os
from pathlib import Path
import sys
import tempfile
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import ANY, MagicMock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from vmsetup import ActionRequired, SetupError, engine, network, web


FIXTURE_VALUE = 'example-only-credential'
FIRST_HOP_NODE = '具体首跳节点'
FIRST_HOP_SHA256 = sha256(FIRST_HOP_NODE.encode()).hexdigest()
PORTS = {'SSH_LOCAL_PORT': 22340, 'BROWSER_VNC_PORT': 22342}
SEQUENCE = ['catalog', 'preview', 'first_hop', 'prepare', 'create', 'network', 'first_hop',
            'verify_egress', 'apps', 'verify']


def request(**overrides):
    return {'env': 'unit-vm', 'subscription': 'local', 'node': 'Node A',
            'landing': {'type': 'ss', 'server': '192.0.2.10', 'port': 443,
                        'cipher': 'aes-128-gcm', 'password': FIXTURE_VALUE},
            'egress_ip': '203.0.113.4', **overrides}


class EngineTests(unittest.TestCase):
    def setUp(self):
        work = self.enter(tempfile.TemporaryDirectory())
        self.home = Path(work)
        self.directory = self.home / 'DevTools/state/vm-setup/unit-vm'
        self.enter(patch.dict(os.environ, {'HOME': str(self.home), 'LIMA_HOME': '/external-instance'}))
        self.calls = MagicMock()
        self.calls.catalog.return_value = [{'id': 'local', 'label': '测试订阅',
                                           'nodes': ['DIRECT', 'Node A', 'Node A', 'REJECT']}]
        self.calls.preview.return_value = {'requires_maintenance': False, 'port': 7897,
                                           'first_hop_sha256': FIRST_HOP_SHA256}
        self.calls.first_hop.return_value = 7897
        self.guest_plan = {'instance': 'new', 'ports': PORTS.copy(), 'requires_maintenance': False}
        self.guest_preview = MagicMock(return_value=self.guest_plan)
        self.ctx = object()
        self.calls.prepare.return_value = self.ctx
        self.calls.verify.return_value = {'deployed': True, 'readiness': 'ready', 'state_dir': FIXTURE_VALUE}
        self.enter(patch.object(engine, 'network', SimpleNamespace(catalog=self.calls.catalog,
                            preview=self.calls.preview, ensure_first_hop=self.calls.first_hop,
                            validate_landing=engine.network.validate_landing)))
        guest = SimpleNamespace(validate_request=engine.guest.validate_request, preview=self.guest_preview)
        for name in ('prepare', 'create', 'network', 'verify_egress', 'apps', 'verify'):
            setattr(guest, name, getattr(self.calls, name))
        self.enter(patch.object(engine, 'guest', guest))

    def enter(self, context):
        result = context.__enter__()
        self.addCleanup(context.__exit__, None, None, None)
        return result

    def names(self):
        return [call[0] for call in self.calls.mock_calls]

    def test_catalog_and_preview_are_read_only(self):
        self.assertEqual(engine.catalog(), [{'id': 'local', 'label': '测试订阅', 'nodes': ['Node A']}])
        plan = engine.preview(request())
        self.assertFalse(plan['requires_maintenance'])
        self.assertIn('7897', plan['summary'])
        self.assertIn('新建 VM 和磁盘', plan['summary'])
        self.assertIn('SSH 22340，浏览器转发 22342', plan['summary'])
        self.assertEqual(plan['first_hop_sha256'], FIRST_HOP_SHA256)
        self.assertEqual(plan['guest'], self.guest_plan)
        self.guest_preview.assert_called_once_with(engine._validated(request()), 7897)
        self.assertNotIn(FIXTURE_VALUE, str(plan))
        self.assertEqual(engine.status('unit-vm')['state'], 'idle')
        self.assertEqual(list(self.home.iterdir()), [])
        self.assertEqual(self.names(), ['catalog', 'catalog', 'preview'])

    def test_missing_or_invalid_selection_blocks_all_writes(self):
        for sources in ([], [{'id': 'local', 'label': '源', 'nodes': ['REJECT']}],
                        [{'id': 'local', 'label': '源', 'nodes': ['Other Node']}]):
            self.calls.catalog.return_value = sources
            with self.assertRaises(ActionRequired):
                engine.preview(request())
            result = engine.run(request())
            self.assertEqual(result['state'], 'action_required')
            self.assertEqual(result['steps'][0]['state'], 'action_required')
            self.assertEqual(list(self.home.iterdir()), [])
        self.calls.preview.assert_not_called()
        self.calls.first_hop.assert_not_called()

    def test_validation_blocks_other_instances_and_proxy_overrides(self):
        for values in ({'env': '../other-vm'}, {'env': 'example'}, {'env': 'UPPER'},
                       {'landing': {**request()['landing'], 'dialer-proxy': 'DIRECT'}},
                       {'landing': {'type': 'http', 'server': '127.0.0.1', 'port': 8080}},
                       {'landing': {'type': 'http', 'server': '192.0.2.10', 'port': True}},
                       {'landing': {'type': 'vless', 'server': '192.0.2.10', 'port': 443,
                                    'ws-opts': {'routing-mark': 7}}},
                       {'egress_ip': 'not-an-ip'}, {'mounts': ['/']}, {'mounts': ['relative']},
                       {'timezone': '../etc/localtime'}, {'maintenance': 'yes'},
                       {'assets': []}, {'assets': {'lima': {'path': '/archive', 'sha256': 'invalid'}}},
                       {'lima_home': '/other-instance'}, {'_first_hop_sha256': FIRST_HOP_SHA256}):
            with self.subTest(values=sorted(values)), self.assertRaises(ActionRequired):
                engine.preview(request(**values))
        self.calls.preview.assert_not_called()
        self.assertEqual(list(self.home.iterdir()), [])

    def test_maintenance_requires_explicit_allowance(self):
        self.calls.preview.return_value['requires_maintenance'] = True
        self.assertTrue(engine.preview(request())['requires_maintenance'])
        result = engine.run(request())
        self.assertEqual(result['state'], 'action_required')
        self.assertEqual(result['steps'][1]['state'], 'action_required')
        self.calls.first_hop.assert_not_called()
        self.assertEqual(list(self.home.iterdir()), [])
        self.assertEqual(engine.run(request(maintenance=True))['state'], 'complete')
        self.assertIs(self.calls.first_hop.call_args_list[0].args[0]['maintenance'], True)
        self.assertIs(self.calls.first_hop.call_args_list[1].args[0]['maintenance'], False)

    def test_existing_guest_maintenance_does_not_authorize_clash_changes(self):
        self.guest_plan.update(instance='existing', requires_maintenance=True)
        plan = engine.preview(request())
        self.assertTrue(plan['requires_maintenance'])
        self.assertIn('复用已有 VM，保留现有磁盘和数据', plan['summary'])
        self.assertIn('已有 VM 的网络配置需要维护', plan['summary'])
        self.assertEqual(engine.run(request(), expected_plan=plan)['state'], 'action_required')
        self.calls.first_hop.assert_not_called()
        self.assertEqual(engine.run(request(maintenance=True), expected_plan=plan)['state'], 'complete')
        self.assertIs(self.calls.first_hop.call_args_list[0].args[0]['maintenance'], False)
        self.assertIs(self.calls.prepare.call_args.args[0]['maintenance'], True)
        self.assertEqual(self.calls.prepare.call_args.kwargs['expected_preview'], self.guest_plan)

    def test_create_allows_its_own_lock_but_not_a_replayed_plan(self):
        cfg = request(create=True)
        plan = engine.preview(cfg)
        self.assertEqual(engine.run(cfg, expected_plan=plan)["state"], "complete")
        old = (self.directory / "status.json").read_bytes()
        self.assertEqual(engine.run(cfg, expected_plan=plan)["state"], "action_required")
        self.assertEqual((self.directory / "status.json").read_bytes(), old)

    def test_create_does_not_replace_competing_progress(self):
        cfg = request(create=True)
        plan = engine.preview(cfg)
        def competing_preview(*args):
            engine._directory("unit-vm", create=True)
            engine._write_progress(self.directory, engine._progress("unit-vm"))
            return self.guest_plan
        self.guest_preview.side_effect = competing_preview
        result = engine.run(cfg, expected_plan=plan)
        self.assertEqual(result["state"], "action_required")
        self.assertEqual(engine.status("unit-vm")["state"], "idle")
        self.calls.first_hop.assert_not_called()
        self.guest_preview.side_effect = None
        self.assertEqual(engine.run(request(create=False))["state"], "complete")

    def test_guest_changes_after_lock_require_a_new_confirmation(self):
        for changes in ({'instance': 'existing'}, {'ports': {**PORTS, 'BROWSER_VNC_PORT': 22343}},
                        {'requires_maintenance': True}):
            with self.subTest(changes=changes):
                self.guest_preview.side_effect = None
                plan = engine.preview(request())

                def drift_under_lock(_request, _host_port):
                    if not self.directory.exists():
                        return self.guest_plan
                    with engine._instance_lock(self.directory) as inactive:
                        return self.guest_plan if inactive else {**self.guest_plan, **changes}

                self.guest_preview.side_effect = drift_under_lock
                result = engine.run(request(maintenance=True), expected_plan=plan)
                self.assertEqual(result, engine.status('unit-vm'))
                self.assertEqual(result['state'], 'action_required')
                self.assertIn('重新预览', result['steps'][1]['message'])
                self.calls.first_hop.assert_not_called()
                self.calls.prepare.assert_not_called()

    def test_live_first_hop_must_use_the_confirmed_port(self):
        self.calls.first_hop.return_value = 7898
        result = engine.run(request(), expected_plan=engine.preview(request()))
        self.assertEqual(result['steps'][2]['state'], 'action_required')
        self.assertIn('重新预览', result['steps'][2]['message'])
        self.calls.prepare.assert_not_called()

    def test_changed_preview_requires_a_new_confirmation(self):
        self.calls.preview.return_value['fingerprint'] = 'a' * 64
        plan = engine.preview(request())
        self.calls.preview.return_value['fingerprint'] = 'b' * 64
        result = engine.run(request(maintenance=True), expected_plan=plan)
        self.assertEqual(result['state'], 'action_required')
        self.assertIn('预览已发生变化', result['steps'][1]['message'])
        self.calls.first_hop.assert_not_called()
        self.assertEqual(list(self.home.iterdir()), [])

    def test_first_proof_is_bound_to_preview_and_second_is_read_only(self):
        self.calls.preview.return_value.update(requires_maintenance=True, fingerprint='a' * 64)
        plan = engine.preview(request())
        self.assertEqual(engine.run(request(maintenance=True), expected_plan=plan)['state'], 'complete')
        first, second = self.calls.first_hop.call_args_list
        self.assertIs(first.args[0]['maintenance'], True)
        self.assertEqual(first.kwargs['expected_fingerprint'], plan['fingerprint'])
        self.assertIs(second.args[0]['maintenance'], False)
        self.assertIsNone(second.kwargs['expected_fingerprint'])
        for probe in (first, second):
            self.assertEqual(probe.kwargs['expected_first_hop_sha256'], FIRST_HOP_SHA256)

    def test_changed_first_hop_identity_invalidates_the_plan_even_with_the_same_port(self):
        plan = engine.preview(request())
        self.calls.preview.return_value['first_hop_sha256'] = 'b' * 64
        final = engine.run(request(), expected_plan=plan)
        self.assertEqual(final['steps'][1]['state'], 'action_required')
        self.calls.first_hop.assert_not_called()

    def test_missing_or_malformed_first_hop_identity_fails_closed(self):
        for candidate in (None, 'A' * 64, 'b' * 63):
            with self.subTest(candidate=candidate):
                self.calls.preview.return_value['first_hop_sha256'] = candidate
                with self.assertRaises(SetupError):
                    engine.preview(request())
                self.assertEqual(engine.run(request())['steps'][1]['state'], 'failed')
        self.calls.first_hop.assert_not_called()

    def test_changed_concrete_node_at_second_proof_blocks_egress_and_apps(self):
        route_plan = SimpleNamespace(root=self.home, port=7897, changed=False)
        landing = request()['landing']
        plans = [(route_plan, [node], {'name': node}, landing) for node in (FIRST_HOP_NODE, '另一个节点')]
        self.calls.first_hop.side_effect = network.ensure_first_hop
        with patch.object(network, '_plan', side_effect=plans), patch.object(network, 'verify_connection') as prove:
            result = engine.run(request())
        prove.assert_called_once_with(self.home, 7897, landing['server'], landing['port'],
                                      [FIRST_HOP_NODE], {'name': FIRST_HOP_NODE})
        self.assertEqual(result['steps'][6]['state'], 'action_required')
        self.assertEqual(self.calls.prepare.call_args.args[0]['_first_hop_sha256'], FIRST_HOP_SHA256)
        self.calls.verify_egress.assert_not_called()
        self.calls.apps.assert_not_called()

    def test_two_proofs_gate_guest_actions_and_retry_revalidates(self):
        cases = (('first_hop', 'first_hop', SEQUENCE[:3]),
                 ('verify_egress', 'egress', SEQUENCE[:8]))
        for name, step, expected in cases:
            with self.subTest(step=step):
                call = getattr(self.calls, name)
                call.side_effect = RuntimeError(FIXTURE_VALUE)
                self.calls.reset_mock()
                result = engine.run(request())
                self.assertEqual(result, engine.status('unit-vm'))
                self.assertEqual(result['state'], 'failed')
                self.assertEqual(next(item for item in result['steps'] if item['id'] == step)['state'], 'failed')
                self.assertEqual(self.names(), expected)
                self.assertNotIn(FIXTURE_VALUE, (self.directory / 'status.json').read_text())
                call.side_effect = None
        self.calls.reset_mock()
        self.assertEqual(engine.run(request()), engine.status('unit-vm'))
        self.assertEqual(engine.status('unit-vm')['state'], 'complete')
        self.assertEqual(self.names(), SEQUENCE)
        guest_request = {**engine._validated(request()), '_first_hop_sha256': FIRST_HOP_SHA256}
        self.calls.prepare.assert_called_once_with(guest_request, 7897, expected_preview=self.guest_plan, report=ANY)
        self.calls.verify.assert_called_once_with(self.ctx, ANY)
        self.assertIn('安装及必检项已完成', engine.status('unit-vm')['steps'][-1]['message'])
        self.assertNotIn(FIXTURE_VALUE, (self.directory / 'status.json').read_text())
        self.assertNotIn(FIRST_HOP_SHA256, (self.directory / 'status.json').read_text())
        self.assertEqual(self.directory.stat().st_mode & 0o777, 0o700)
        for path in self.directory.iterdir():
            self.assertEqual(path.stat().st_mode & 0o777, 0o600)

    def test_explicit_material_rechecked_before_shared_changes_and_resume(self):
        self.calls.preview.return_value['requires_maintenance'] = True
        source = self.home / 'package'
        data = b'valid'
        package = {'path': str(source), 'sha256': sha256(data).hexdigest()}
        self.enter(patch.object(engine.guest_assets, 'CLAUDE_SHA256', package['sha256']))
        config = request(assets={'claude': package}, maintenance=True)
        with self.assertRaisesRegex(SetupError, 'claude 材料不存在'):
            engine.preview(config)
        source.write_bytes(data)
        plan = engine.preview(config)
        source.write_bytes(b'replaced')
        for prior in (plan, None):
            result = engine.run(config, expected_plan=prior)
            self.assertEqual(result['state'], 'action_required')
            self.assertIn('SHA-256', result['steps'][1]['message'])
            self.calls.first_hop.assert_not_called()
        source.write_bytes(data)
        self.assertEqual(engine.run(config, expected_plan=plan)['state'], 'complete')

    def test_app_progress_visible_while_deploying(self):
        snapshots = []
        def download(ctx, report):
            report('Claude Code · 第 2 次下载，已接收 128,348,160 字节')
            snapshots.append(engine.status('unit-vm')['steps'][-2])
        self.calls.apps.side_effect = download
        self.assertEqual(engine.run(request())['state'], 'complete')
        self.assertEqual(snapshots[0]['state'], 'running')
        self.assertIn('128,348,160', snapshots[0]['message'])

    def test_saved_deployment_requires_fresh_verification(self):
        self.calls.verify.return_value['deployed_version'] = '2.1.345'
        completed = engine.run(request())
        self.assertEqual(engine.status('unit-vm'), completed)
        self.assertIs(completed['deployed'], True)
        with web.Server(engine) as reopened:
            record = reopened.status('unit-vm')
        self.assertIs(record['deployed'], True)
        self.assertEqual(record['readiness'], 'unverified')
        self.assertEqual(record['login'], 'unverified')
        self.assertEqual(record['deployed_version'], '2.1.345')
        self.assertRegex(record['verified_at'], r'^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\+00:00$')
        self.assertNotIn(FIXTURE_VALUE, (self.directory / 'status.json').read_text())

        ledger = self.directory / 'status.json'
        old_record = {key: completed[key] for key in ('env', 'state', 'steps')}
        ledger.write_text(json.dumps(dict(old_record, pairing='pending')))
        legacy = engine.status('unit-vm')
        self.assertIs(legacy['deployed'], True)
        self.assertEqual(legacy['readiness'], 'unverified')
        self.assertNotIn('deployed_version', legacy)
        self.assertNotIn('verified_at', legacy)

    def test_failed_retry_does_not_reuse_previous_evidence(self):
        self.calls.verify.return_value['deployed_version'] = '2.1.345'
        self.assertIn('verified_at', engine.run(request()))

        def fail(ctx, report):
            report('复用 Firefox 和 noVNC\n正在核验签名')
            raise SetupError('发布清单签名未通过，未覆盖原程序。')

        self.calls.apps.side_effect = fail
        result = engine.run(request())
        self.assertEqual(result, engine.status('unit-vm'))
        self.assertEqual(result['state'], 'failed')
        self.assertNotIn('verified_at', result)
        self.assertNotIn('deployed_version', result)
        self.assertIn('复用 Firefox', result['steps'][-2]['message'])
        self.assertIn('未覆盖原程序', result['steps'][-2]['message'])
        self.calls.apps.side_effect = None
        self.calls.verify.return_value['deployed_version'] = '2.1.345\n' + FIXTURE_VALUE
        completed = engine.run(request())
        self.assertNotIn('deployed_version', completed)
        self.assertIn('verified_at', completed)
        self.assertNotIn(FIXTURE_VALUE, (self.directory / 'status.json').read_text())

    def test_changed_first_hop_port_blocks_app_installation(self):
        self.calls.first_hop.side_effect = [7897, 7898]
        result = engine.run(request())
        self.assertEqual(result['state'], 'failed')
        self.assertIn('端口', result['steps'][6]['message'])
        self.calls.verify_egress.assert_not_called()
        self.calls.apps.assert_not_called()

    def reader(self):
        directory = engine._directory('unit-vm', create=True)
        with engine._instance_lock(directory, create=True) as acquired:
            self.assertTrue(acquired)
        lease = self.enter(ExitStack())
        self.assertTrue(lease.enter_context(engine._instance_lock(directory)))
        return lease

    def test_short_read_lock_retries_and_rechecks_plan(self):
        cfg = request(create=True)
        plan = engine.preview(cfg)
        for drift in (True, False):
            reader = self.reader()
            def release(_delay):
                reader.close()
                if drift:
                    self.calls.preview.return_value['port'] += 1
            with patch.object(engine.time, 'sleep', side_effect=release) as wait:
                result = engine.run(cfg, expected_plan=plan)
            wait.assert_called_once()
            if drift:
                self.assertTrue(result['not_started'])
                self.assertIn('重新预览', result['steps'][1]['message'])
                self.calls.first_hop.assert_not_called()
                self.assertFalse((self.directory / 'status.json').exists())
                self.calls.preview.return_value['port'] -= 1
            else:
                self.assertEqual(result['state'], 'complete')
                self.calls.create.assert_called_once()

    def test_web_refusal_keeps_ledger_and_next_ticket_runs(self):
        cfg = request(mounts=[])
        with web.Server(engine) as server:
            def start():
                ticket = server.prepare(cfg)['ticket']
                server.start(dict(ticket=ticket, maintenance=False))
                server.thread.join(2)
                self.assertFalse(server.thread.is_alive())
                return server.status('unit-vm', attempt=True, ticket=ticket, resolve=False)

            with self.reader():
                denied = start()
                self.assertEqual(denied['state'], 'action_required')
                self.assertIn('本次部署未启动', denied['error'])
                self.assertEqual(server.status('unit-vm', resolve=False)['state'], 'idle')
                self.calls.first_hop.assert_not_called()
            self.assertEqual(start()['state'], 'complete')
            self.calls.create.assert_called_once()

    def test_persistent_reader_and_maintenance_writer_do_not_accept_deployment(self):
        cfg = request()
        plan = engine.preview(cfg)
        with self.reader(), patch.object(engine.time, 'sleep') as wait:
            result = engine.run(cfg, expected_plan=plan)
            self.assertEqual(result['state'], 'action_required')
            self.assertIn('本次部署未启动', result['steps'][1]['message'])
            self.assertTrue(0 < sum(call.args[0] for call in wait.call_args_list) < 1)
            self.assertEqual(engine.status('unit-vm')['state'], 'idle')
        with engine._instance_lock(self.directory, create=True) as held, patch.object(engine.time, 'sleep') as wait:
            self.assertTrue(held)
            self.assertTrue(engine.run(cfg)['not_started'])
            wait.assert_not_called()
        self.assertFalse((self.directory / 'status.json').exists())
        self.calls.first_hop.assert_not_called()

    def test_confirmed_request_losing_race_after_preview_is_not_joined(self):
        cfg = request()
        plan = engine.preview(cfg)
        def competitor(_request):
            directory = engine._directory('unit-vm', create=True)
            self.assertTrue(self.enter(engine._instance_lock(directory, create=True)))
            engine._write_progress(directory, engine._progress('unit-vm', 'running'))
            return self.calls.preview.return_value
        self.calls.preview.side_effect = competitor
        self.assertTrue(engine.run(cfg, expected_plan=plan)['not_started'])
        self.assertEqual(engine.status('unit-vm')['state'], 'running')
        self.calls.first_hop.assert_not_called()

    def test_same_instance_joins_active_run(self):
        entered = threading.Event()
        release = threading.Event()
        results = []

        def block(_ctx, report):
            report('正在启动 VM 和反向隧道')
            entered.set()
            if not release.wait(5):
                raise RuntimeError('test did not release')

        self.calls.create.side_effect = block
        thread = threading.Thread(target=lambda: results.append(engine.run(request())))
        thread.start()
        try:
            self.assertTrue(entered.wait(5))
            active = engine.status('unit-vm')
            self.assertEqual(active['state'], 'running')
            self.assertEqual(active['steps'][4]['state'], 'running')
            self.assertIn('反向隧道', active['steps'][4]['message'])
            self.assertEqual(engine.run(request()), active)
            other = request(egress_ip='203.0.113.5')
            denied = engine.run(other, expected_plan=engine.preview(other))
            self.assertTrue(denied['not_started'])
            self.assertEqual(denied['state'], 'action_required')
            self.assertEqual(engine.status('unit-vm'), active)
            self.assertEqual(engine.status('another-vm')['state'], 'idle')
            self.calls.prepare.assert_called_once()
            self.calls.create.assert_called_once()
        finally:
            release.set()
            thread.join(5)
        self.assertFalse(thread.is_alive())
        self.assertEqual(results[0]['state'], 'complete')

    def test_abandoned_run_can_resume(self):
        self.calls.create.side_effect = SystemExit
        with self.assertRaises(SystemExit):
            engine.run(request())
        result = engine.status('unit-vm')
        self.assertEqual(result['state'], 'action_required')
        self.assertEqual(result['steps'][4]['state'], 'action_required')
        self.calls.create.side_effect = None
        self.calls.reset_mock()
        self.assertEqual(engine.run(request())['state'], 'complete')
        self.assertEqual(self.names(), SEQUENCE)

    def test_progress_refuses_redirects_and_tampered_permissions(self):
        foreign = self.home / 'other'
        foreign.mkdir(mode=0o700)
        self.directory.parent.mkdir(parents=True, mode=0o700)
        self.directory.symlink_to(foreign, target_is_directory=True)
        with self.assertRaises(SetupError):
            engine.status('unit-vm')
        with self.assertRaises(SetupError):
            engine.run(request())
        self.assertEqual(list(foreign.iterdir()), [])
        self.directory.unlink()
        self.directory.mkdir(mode=0o700)
        foreign_state = foreign / 'status.json'
        foreign_state.write_text('{}')
        foreign_state.chmod(0o600)
        os.link(foreign_state, self.directory / 'status.json')
        with self.assertRaises(SetupError):
            engine.run(request())
        self.calls.first_hop.assert_not_called()
        self.assertEqual((foreign / 'status.json').read_text(), '{}')


if __name__ == '__main__':
    unittest.main()
