"""Local console over loopback with synthetic profiles, fake applications and no public network."""
import json
import os
from pathlib import Path
import stat
import subprocess
import threading
from unittest.mock import patch

from test_host_environments import HostCase
from test_vm_web import request_body
from host_fixture import snapshot
from vmsetup import engine, hosts, local, web


class LocalTests(HostCase):
    def setUp(self):
        super().setUp()
        self.directory = self.mac.state / "web"

    def test_local_error_expires_when_record_changes(self):
        self.server.local_job = {"ticket": "fixture", "running": True}
        with patch.object(local, "run", side_effect=local.Problem("部署失败")), \
                patch.object(local, "status", return_value={"state": "idle"}) as status:
            self.server.run_local({}, None)
            self.assertEqual(self.post("local/status")["message"], "部署失败")
            status.return_value = {"state": "complete", "name": "work"}
            self.assertEqual(self.post("local/status"), status.return_value)
            status.return_value = {"state": "idle"}
            self.assertEqual(self.post("local/status"), status.return_value)

    def test_named_early_failure_identifies_target(self):
        self.server.local_job = dict(name="studio", running=False, error="中断", base_status={"state":"idle"})
        with patch.object(local, "status", return_value={"state":"idle"}):
            result = self.post("local/status")
        self.assertEqual(result["name"], "studio")
        self.assertTrue(result["early"])

    def test_terminal_uses_managed_launcher_and_private_workspace(self):
        host = self.deploy("work")
        body = dict(kind="host", name="work", confirmed=True)
        with patch.object(web, "open_terminal") as launch:
            self.assertTrue(self.post("terminal", body)["opened"])
            workspace = self.mac.home / "DevTools/workspaces/claude-work"
            launch.assert_called_once_with(["/usr/bin/env", "-C", str(workspace), str(host.launcher)])
            self.assertEqual(stat.S_IMODE(workspace.stat().st_mode), 0o700)
            self.post("terminal", body, expected=409)
            self.server.next_terminal = 0
            workspace.rmdir()
            workspace.symlink_to(self.mac.home)
            self.post("terminal", body, expected=409)
            workspace.unlink()
            self.server.next_terminal = 0
            host.launcher.write_text("changed")
            self.post("terminal", body, expected=409)
            self.assertEqual(launch.call_count, 1)

    def test_damaged_records_are_isolated_and_never_republished(self):
        self.deploy("blue")
        self.deploy("green")
        broken = self.directory / "blue/status.json"
        broken.write_text('{"name":"blue"}')
        rows = {row["name"]: row for row in self.post("local/list")["hosts"]}
        self.assertTrue(rows["blue"]["last"]["record_error"])
        self.assertEqual(rows["green"]["last"]["state"], "complete")
        self.assertTrue(rows["green"]["ready"])
        self.post("local/preview", {"name":"blue", "resume":True}, expected=422)
        self.assertEqual(broken.read_text(), '{"name":"blue"}')
        ledger = self.directory / "status.json"
        for raw in ('{', '{}', '{"name":"green"}', '[]', '{"name":[]}', '{"name":"green","state":"complete","step":"app","code":"private-value"}'):
            ledger.write_text(raw)
            with self.subTest(raw=raw):
                status = self.post("local/status")
                self.assertTrue(status["record_error"])
                self.assertEqual(status["state"], "action_required")
                self.assertNotIn("private-value", str(status))
        with engine._instance_lock(self.directory, create=True):
            self.assertEqual(self.post("local/status")["state"], "running")
        broken.chmod(0o644)
        self.assertTrue(local.status("blue")["record_error"])

    def prepare_publish(self):
        request = self.request_for("work")
        plan = self.post("local/preview", request)
        self.assertEqual(self.run_stage(plan)["state"], "action_required")
        self.add_listener(plan["port"])
        self.effective()
        return {**request, "resume": True}

    def test_host_auto_route_publication_and_drift(self):
        from vmsetup import network
        self.mac.write(self.mac.subscription, json.dumps({'proxies':self.network['proxies'], 'rules':['MATCH,DIRECT']}))
        source = network.catalog()[0]
        node = self.network['proxies'][0]
        body = dict(env='work', landing=dict(server='192.0.2.10', port=443, type='socks5'),
                    resume=False, subscription=source['id'], node=node['name'], mounts=[])
        self.mock(patch.object(web.egress, 'measure', side_effect=lambda req: dict(
            req, source_digest=network.node_digest(node), egress_ip='203.0.113.8', timezone='Europe/Paris')))
        self.mock(patch.object(network.clash, 'offline_validate'))
        verify = self.mock(patch.object(network, 'verify_connection'))
        plan = self.post('local/prepare', body)
        self.assertTrue(plan['maintenance'])
        paused = self.run_stage(plan)
        self.assertEqual(paused['state'], 'action_required', paused)
        self.assertEqual([(s["id"], s["state"]) for s in paused["steps"]], [
            ("check", "complete"), ("dependencies", "complete"), ("listener", "complete"),
            ("reload", "action_required")])
        body['resume'] = True
        self.assertEqual(self.post('local/prepare', body)['action'], 'reload')
        self.network.update(network.helper('host-options', b'', self.mac.subscription.parent.parent)['candidate'])
        self.effective()
        history = self.post('local/list')['hosts'][0]
        self.assertTrue(history['recover'])
        self.assertFalse(history.get('canCancel'))
        self.post('maintenance/preview',dict(kind='reservation',name='work',remove=True),expected=409)
        before = snapshot(self.mac.effective.parent)
        ready = self.post('local/prepare', body)
        self.assertEqual(ready['action'], 'publish')
        verify.assert_not_called()
        with patch.object(local.clash,'preview_network') as rewrite, patch.object(web.egress,'measure') as measure:
            found = self.post('local/preview',dict(name='work',resume=True))
            self.assertEqual(found['action'],'publish')
            self.assertEqual(found['port'],ready['port'])
            self.assertEqual(self.run_stage(found)['state'],'complete')
            rewrite.assert_not_called()
            measure.assert_not_called()
        self.assertEqual(before,snapshot(self.mac.effective.parent))
        verify.assert_called()
        from vmsetup import network_probe
        root = self.mac.subscription.parent.parent
        overlay = next(self.mac.subscription.parent.glob('m-asvm-*.yaml'))
        overlay.write_text('listeners: []\n')
        self.network['listeners'] = []
        self.effective()
        saved = {'name': 'work', 'resume': True}
        repair = self.post('local/preview', saved)
        self.assertEqual(repair['action'], 'listener')
        self.assertTrue(self.run_stage(repair)['reload_required'])
        self.network.update(network.helper('host-options', b'', root)['candidate'])
        self.mock(patch.object(network_probe, 'controller_path'))
        def verify_binding(*args, route, host_pid):
            self.assertEqual(host_pid, 42)
            network_probe.controller_endpoint(root, args[5], route)
        verify.side_effect = verify_binding
        for kind in ('mixed', 'http'):
            if kind == 'http':
                self.network['listeners'][0].update(name='legacy', type=kind)
            self.effective()
            ready = self.post('local/preview', saved)
            self.assertEqual(ready['action'], 'publish')
            self.assertEqual(self.run_stage(ready)['state'], 'complete')
            self.assertEqual(verify.call_args.kwargs['route']['listeners'], self.network['listeners'][0])
        self.network['proxies'][-1]['server'] = '192.0.2.20'
        self.effective()
        self.assertFalse(self.post('local/list')['hosts'][0]['checks']['listener'])

    def test_two_vps_without_subscription_nodes_survive_reload(self):
        from vmsetup import network
        self.network.update({'proxies': [], 'proxy-groups': []})
        self.mac.write(self.mac.subscription, json.dumps(self.network))
        self.effective()
        with self.assertRaisesRegex(web.SetupError, '未找到'):
            network.catalog()
        first = dict(type='socks5', server='8.8.4.4', port=1080, username='demo', password='entry-fixture')
        body = dict(env='work', first_hop=first, mounts=[],
                    landing=dict(type='socks5', server='1.1.1.1', port=443, username='demo', password='exit-fixture'))
        self.mock(patch.object(web.egress, 'fetch', return_value=dict(ip='8.8.8.8', timezone='Europe/Paris')))
        self.mock(patch.object(network.clash, 'offline_validate'))
        verify = self.mock(patch.object(network, 'verify_connection'))
        seen = self.post('local/measure', body)
        self.assertNotIn('fixture', json.dumps(seen))
        body.update(resume=False, seen_exit={k:seen[k] for k in ('egress_ip','timezone')})
        plan = self.post('local/prepare', body)
        self.assertNotIn('fixture', json.dumps(plan))
        self.assertEqual(self.run_stage(plan)['state'], 'action_required')
        body['resume'] = True
        self.assertEqual(self.post('local/prepare', body)['action'], 'reload')
        self.network.update(network.helper('host-options', b'', self.mac.subscription.parent.parent)['candidate'])
        self.effective()
        ready = self.post('local/prepare', body)
        self.assertEqual(ready['action'], 'publish')
        verify.assert_not_called()
        self.assertEqual(self.run_stage(ready)['state'], 'complete')
        self.assertEqual(verify.call_args.args[5]['server'], first['server'])
        self.assertEqual(verify.call_args.kwargs['route']['proxies']['dialer-proxy'], verify.call_args.args[5]['name'])
        self.assertNotIn('fixture', json.dumps(self.post('local/status')))

    def compatible_script_request(self, *, reserved, rewrite=False):
        from vmsetup import network
        script = 'function main(c) {return c}'
        if rewrite:
            site = 'GEOSITE,google,示例出口'
            script = 'function main(config) { config.rules.unshift("' + site + '"); return config; }'
            self.network['rules'].insert(0, site)
            self.effective()
        self.mac.write(self.mac.subscription.with_name('custom.js'), script)
        self.mac.write(self.mac.registry, self.mac.registry.read_text() +
                       '- {uid: Script, type: script, file: custom.js}\n')
        node = self.network['proxies'][0]
        body = dict(env='work', landing=dict(server='192.0.2.10', port=443, type='socks5'),
                    resume=False, subscription=network.catalog()[0]['id'], node=node['name'], mounts=[])
        self.mock(patch.object(web.egress, 'measure', side_effect=lambda req: dict(
            req, source_digest=network.node_digest(node), egress_ip='203.0.113.8', timezone='Europe/Paris')))
        self.mock(patch.object(network.clash, 'offline_validate'))
        self.assertFalse(self.post('local/access')['notice'])
        if not reserved:
            return body
        with patch.object(hosts, 'route_options', side_effect=lambda root: network.helper('host-options', b'', root)):
            old = self.post('local/prepare', body)
            self.assertEqual(old['action'], 'reserve')
            self.assertTrue(self.run_stage(old)['reload_required'])
        return dict(body, resume=True)

    def test_legacy_reservation_refuses_changed_profile_before_write(self):
        body = self.compatible_script_request(reserved=True)
        plan = self.post('local/prepare', body)
        self.assertEqual(plan['action'], 'listener')
        self.mac.write(self.mac.subscription.with_name('user-edit.yaml'), 'rules: []')
        before = snapshot(self.mac.effective.parent)
        self.assertEqual(self.run_stage(plan)['state'], 'action_required')
        self.assertEqual(self.post('local/prepare', body)['action'], 'reload')
        self.assertEqual(snapshot(self.mac.effective.parent), before)

    def test_compatible_script_resumes_only_untouched_legacy_reservation(self):
        from vmsetup import network
        body = self.compatible_script_request(reserved=True, rewrite=True)
        host = hosts.envs.managed(self.mac.home, 'work')
        original = host.owner.read_bytes()
        with patch.object(hosts, 'available', return_value=False):
            self.assertEqual(self.post('local/prepare', body)['action'], 'reload')
        self.post('local/prepare', dict(body, landing=dict(body['landing'], port=444)), expected=422)
        plan = self.post('local/prepare', body)
        self.assertEqual(plan['action'], 'listener')
        self.assertEqual(plan['port'], host.ownership()['port'])
        self.assertTrue(plan['maintenance'])
        self.assertTrue(self.run_stage(plan)['reload_required'])
        before = snapshot(self.mac.effective.parent)
        pending = self.post('local/prepare', body)
        self.assertEqual(pending['action'], 'reload')
        self.assertFalse({'manual', 'needs', 'differences', 'ticket'} & pending.keys())
        self.assertEqual(snapshot(self.mac.effective.parent), before)
        self.assertEqual(host.owner.read_bytes(), original)
        candidate = hosts.route_options(self.mac.effective.parent)['candidate']
        self.assertEqual(candidate['rules'][0], 'GEOSITE,google,示例出口')
        self.network['listeners'].append(dict(candidate['listeners'][0], proxy='DIRECT'))
        self.effective()
        self.assertIn('监听', self.post('local/prepare', body)['needs'])
        self.network.update(candidate)
        self.effective()
        ready = self.post('local/prepare', body)
        self.assertEqual(ready['action'], 'publish')
        with patch.object(network, 'verify_connection') as verify:
            self.assertEqual(self.run_stage(ready)['state'], 'complete')
            verify.assert_called_once()
        self.assertEqual(host.owner.read_bytes(), original)

    def test_quit_before_write_requires_fresh_maintenance_confirmation(self):
        body = self.compatible_script_request(reserved=False)
        plan = self.post("local/prepare", body)
        self.assertTrue(plan["relaunch"])
        with patch.object(local.clash, "apply_network", side_effect=local.runtime.SetupError("更新扩展引用前请退出")):
            status = self.run_stage(plan)
        self.assertTrue(status["quit_required"])
        self.assertNotIn("reload_required", status)
        retry = self.post("local/prepare", dict(body, resume=True))
        self.assertEqual(retry["action"], "listener")
        self.assertTrue(retry["maintenance"])
        self.assertNotEqual(retry["ticket"], plan["ticket"])

    def test_script_auto_write_requires_reload_and_does_not_rewrite(self):
        from vmsetup import network
        body = self.compatible_script_request(reserved=False)
        plan = self.post('local/prepare', body)
        self.assertEqual(plan['action'], 'listener')
        self.assertTrue(self.run_stage(plan)['reload_required'])
        body['resume'] = True
        pending = self.post('local/prepare', body)
        self.assertEqual(pending['action'], 'reload')
        self.assertNotIn('manual', pending)
        self.network.update(network.helper('host-options', b'', self.mac.effective.parent)['candidate'])
        self.effective()
        self.assertEqual(self.post('local/prepare', body)['action'], 'publish')

    def test_manual_parameters_require_reservation_and_explicit_request(self):
        from vmsetup import network, network_probe
        self.mac.write(self.mac.subscription.with_name('custom.js'), 'function main(c) { c.listeners = []; return c }')
        self.mac.write(self.mac.registry, self.mac.registry.read_text() +
                       '- {uid: Script, type: script, file: custom.js}\n')
        body = dict(env='work', resume=False, mounts=[],
                    first_hop=dict(type='socks5', server='8.8.4.4', port=1080, tls=False),
                    landing=dict(type='hysteria2', server='exit.example', port=443, password='fixture-secret'))
        answer = {'Status': 0, 'Answer': [{'type': 1, 'data': '1.1.1.1'}]}
        self.mock(patch.object(web.egress, 'fetch', side_effect=lambda hops, url:
                               answer if 'resolve?' in url else dict(ip='8.8.8.8', timezone='Europe/Paris')))
        self.post('local/prepare', dict(body, manual_help=True), expected=400)
        self.post('local/prepare', dict(body, resume=True, manual_help=True), expected=422)
        plan = self.post('local/prepare', body)
        self.assertEqual(plan['action'], 'reserve')
        self.assertNotIn('1.1.1.1', str(plan))
        self.assertTrue(self.run_stage(plan)['reload_required'])
        body['resume'] = True
        self.assertNotIn('1.1.1.1', str(self.post('local/prepare', body)))
        first = dict(body['first_hop'], name=plan['first'])
        first.pop('tls')
        first['private-key-label'] = 'private-value'
        self.network['proxies'].append(first)
        self.effective()
        pending = self.post('local/prepare', body)
        self.assertIn('tls', str(pending.get('differences')))
        help_plan = self.post('local/prepare', dict(body, manual_help=True))
        hints = str(help_plan['guidance'])
        for required in ('1.1.1.1', 'tls: false', 'sni', 'udp: true'):
            self.assertIn(required, hints)
        for private in ('fixture-secret', 'exit.example', '8.8.4.4'):
            self.assertNotIn(private, str(help_plan))
        self.assertNotIn('private-key-label', str(help_plan))
        self.assertNotIn('private-value', str(help_plan))
        del first['private-key-label']
        first.update(tls=False, udp=True)
        self.network['proxies'].append(dict(body['landing'], name=plan['group']+'-exit',
            server='1.1.1.1', sni='exit.example', **{'dialer-proxy': plan['first'], 'ip-version': 'ipv4'}))
        self.network['proxy-groups'].append(dict(type='select', name=plan['group'], proxies=[plan['group']+'-exit']))
        self.network['listeners'].append(dict(type='mixed', name=plan['group']+'-in',
            listen='127.0.0.1', port=plan['port'], proxy=plan['group']))
        self.effective()
        with patch.object(network_probe, 'controller_path'), patch.object(network, 'verify_connection',
                side_effect=lambda *args, route, host_pid: network_probe.controller_endpoint(args[0], args[5], route)):
            self.assertEqual(self.run_stage(self.post('local/prepare', body))['state'], 'complete')
        self.assertNotIn('1.1.1.1', str(self.post('local/status')))

    def test_manual_script_reserves_then_rechecks_without_writing_clash(self):
        from vmsetup import network
        script = self.mac.subscription.with_name('custom.js')
        self.mac.write(script, 'function main(config) { throw Error("private"); }')
        self.mac.write(self.mac.registry, self.mac.registry.read_text() +
                       '- {uid: Script, type: script, file: custom.js}\n')
        node = self.network['proxies'][0]
        body = dict(env='work', landing=dict(server='192.0.2.10', port=443, type='socks5'),
                    resume=False, subscription=network.catalog()[0]['id'], node=node['name'], mounts=[])
        measured = dict(source_digest=network.node_digest(node), egress_ip='203.0.113.8', timezone='Europe/Paris')
        self.mock(patch.object(web.egress, 'measure', side_effect=lambda req: dict(req, **measured)))
        verify = self.mock(patch.object(network, 'verify_connection'))
        write = self.mock(patch.object(local.clash, 'apply_network'))
        preview = self.mock(patch.object(local.clash, 'preview_network'))
        occupied = self.post('local/prepare', body)['port']
        self.add_listener(occupied)
        self.effective()
        before = snapshot(self.mac.effective.parent)
        plan = self.post('local/prepare', body)
        self.assertEqual(plan['action'], 'reserve')
        self.assertNotEqual(plan['port'], occupied)
        self.assertFalse(plan['maintenance'])
        self.assertNotIn('private', json.dumps(plan))
        self.assertNotIn(body['landing']['server'], json.dumps(plan))
        self.assertTrue(self.run_stage(plan)['reload_required'])
        body['resume'] = True
        pending = self.post('local/prepare', body)
        self.assertEqual(pending['action'], 'reload')
        self.assertEqual(pending['port'], plan['port'])
        self.assertIn('首跳', pending['needs'])
        self.assertNotIn('ticket', pending)
        self.assertEqual(snapshot(self.mac.effective.parent), before)
        self.post('local/preview', {'name': 'work', 'resume': True}, expected=422)
        route = network.dedicated_route(dict(body, **measured), plan['first'], plan['port'])
        self.assertEqual(route['listeners']['proxy'], plan['group'])
        first = dict(node, name=plan['first'])
        self.network['proxies'].append(first)
        for key, value in route.items():
            self.network[key].append(value)
        self.effective()
        first['port'] += 1
        self.effective()
        self.assertIn('首跳', self.post('local/prepare', body)['needs'])
        first['port'] -= 1
        self.effective()
        verify.assert_not_called()
        before = snapshot(self.mac.effective.parent)
        ready = self.post('local/prepare', body)
        self.assertEqual(ready['action'], 'publish')
        verify.side_effect = network.ActionRequired('fixture')
        self.assertEqual(self.run_stage(ready)['state'], 'failed')
        self.assertFalse(hosts.envs.managed(self.mac.home, 'work').entry.exists())
        verify.side_effect = None
        self.assertEqual(self.run_stage(self.post('local/prepare', body))['state'], 'complete')
        self.assertEqual(verify.call_args.args[5], first)
        self.assertTrue(self.post('local/options', {'resume': 'work'})['saved'])
        again = self.post('local/preview', {'name': 'work', 'resume': True})
        self.assertEqual(self.run_stage(again)['state'], 'complete')
        self.assertEqual(verify.call_count, 3)
        self.assertEqual(snapshot(self.mac.effective.parent), before)
        self.network['listeners'].pop()
        self.effective()
        self.post('local/preview', {'name': 'work', 'resume': True}, expected=422)
        self.mac.write(script, '')
        self.post('local/preview', {'name': 'work', 'resume': True}, expected=422)
        write.assert_not_called()
        preview.assert_not_called()

    def test_first_retry_reuse_and_private_progress(self):
        self.assertEqual(self.post("local/status"), {"state": "idle"})
        request = self.prepare_publish()
        host = hosts.envs.managed(self.mac.home, "work")
        before = snapshot(self.mac.home)
        plan = self.post("local/preview", request)
        self.assertEqual(plan["action"], "publish")
        self.assertEqual(before, snapshot(self.mac.home))
        with patch.object(local.runtime, "check_proxy", side_effect=ValueError("private-value")):
            result = self.run_stage(plan)
        self.assertEqual(result["state"], "failed")
        self.assertEqual([s["state"] for s in result["steps"]],
                         ["complete"] * 3 + ["failed"] + ["pending"] * 3)
        self.assertFalse(host.config.exists())
        self.assertFalse(host.entry.exists())
        self.assertEqual(self.run_stage(self.post("local/preview", request))["state"], "complete")
        self.assertEqual(stat.S_IMODE(host.config.stat().st_mode), 0o600)
        config_time = host.config.stat().st_mtime_ns
        again = self.run_stage(self.post("local/preview", {"name":"work", "resume":True}))
        self.assertEqual(again["state"], "complete")
        self.assertEqual([s["state"] for s in again["steps"]], ["complete"] * 7)
        self.assertEqual(host.config.stat().st_mtime_ns, config_time)
        ledger = self.directory / "status.json"
        self.assertEqual(stat.S_IMODE(ledger.stat().st_mode), 0o600)
        self.assertEqual(stat.S_IMODE(self.directory.stat().st_mode), 0o700)
        for value in [str(self.mac.root), str(plan["port"]), request["egress_ip"], plan["ticket"], "private-value"]:
            self.assertNotIn(value, ledger.read_text() + json.dumps(result) + json.dumps(again))
        engine._write_progress(self.directory, {"name":"work", "state":"running", "step":"exit", "code":"exit"})
        with engine._instance_lock(self.directory, create=True):
            self.assertEqual(self.post("local/status")["state"], "running")
        self.assertEqual(self.post("local/status")["state"], "action_required")
        self.assertNotIn("steps", self.post("local/status"))
        engine._write_progress(self.directory, {"name":"work", "state":"running", "step":"check",
                                                "code":"check", "action":"publish", "review":True})
        interrupted = self.post("local/status")
        self.assertEqual(interrupted["steps"][4]["id"], "review")
        self.assertEqual(interrupted["steps"][4]["state"], "action_required")

    def test_legacy_web_disabled_and_progress_ignored(self):
        self.mac.write(self.mac.config, "broken")
        self.mac.state.mkdir(parents=True, mode=0o700)
        self.directory.mkdir(mode=0o700)
        for state in ("running", "complete", "action_required"):
            engine._write_progress(self.directory, {"state": state, "step":"app", "code":"done"})
            self.assertEqual(self.post("local/status"), {"state": "idle"})
        before = snapshot(self.mac.home)
        self.post("local/detect", expected=404)
        self.assertEqual(self.post("local/list")["hosts"], [])
        self.post("local/verify", {"name":"kit"}, expected=404)
        for body in ({}, {"port":"17898","egress_ip":"203.0.113.8"}, {"choice":"legacy"},
                     {"config_file":str(self.mac.config)}, {"subscription_file":str(self.mac.subscription)},
                     {"group":"sample"}, {"dependencies":True, "port":"17898"}):
            self.post("local/preview", body, expected=400)
        self.assertFalse(self.server.tickets)
        self.assertEqual(before, snapshot(self.mac.home))

    def test_tickets_permissions_and_drift(self):
        self.post("local/status", headers={"X-Panel-Nonce": "bad"}, expected=403)
        self.post("local/preview", headers={"X-Panel-Write-Token": "bad"}, expected=403)
        for data in ({"env": "local"}, {"choice": "bogus"}, {"port": 1234}, {"group": "\n"},
                     {"config_file": "../x"}, {"subscription_file": "/foo/../bar"}):
            self.post("local/preview", data, expected=400)
        request = self.prepare_publish()
        with patch.object(web, "PREVIEW_TTL", -1):
            expired = self.post("local/preview", request)
        self.post("local/run", {"ticket": expired["ticket"], "maintenance": False}, expected=409)
        vm = self.post("preview", {**request_body(), "env": "local"})
        plan = self.post("local/preview", request)
        self.post("run", {"ticket": plan["ticket"], "maintenance": True}, expected=409)
        self.post("local/run", {"ticket": vm["ticket"], "maintenance": False}, expected=409)
        self.network['rules'] = self.network['rules'][:13]
        self.effective()
        self.assertEqual(self.run_stage(plan)["state"], "failed")
        self.assertFalse(hosts.envs.managed(self.mac.home, "work").entry.exists())
        self.assertEqual(self.post("status", {"env": "local"})["state"], "idle")

    def test_vm_and_host_mutex_and_replay(self):
        request = self.prepare_publish()
        vm = self.post("preview", {**request_body(), "env": "local"})
        start_vm = {"ticket": vm["ticket"], "maintenance": True}
        plan = self.post("local/preview", request)
        start = {"ticket": plan["ticket"], "maintenance": False}
        began, release = threading.Event(), threading.Event()
        def block(*_):
            began.set()
            self.assertTrue(release.wait(5))
        with patch.object(local.runtime, "check_proxy", side_effect=block) as verify:
            self.post("local/run", start, expected=202)
            self.assertTrue(began.wait(3))
            self.post("local/run", start, expected=202)
            self.post("run", start_vm, expected=409)
            self.assertEqual(self.post("instances")["instances"], [])
            progress = self.post("local/status")
            self.assertEqual(progress["state"], "running")
            self.assertEqual([(s["id"], s["state"]) for s in progress["steps"] if s["state"] == "running"],
                             [("exit", "running")])
            release.set()
            self.server.thread.join(5)
            self.assertEqual(verify.call_count, 1)
        retry = self.post("local/preview", {"name":"work", "resume":True})
        self.post("run", start_vm, expected=202)
        self.assertTrue(self.engine.entered.wait(3))
        self.post("local/run", {**start, "ticket": retry["ticket"]}, expected=409)
        self.assertEqual(self.post("local/status")["state"], "complete")
        self.engine.release.set()

    def test_manual_install_clears_dependency_failure(self):
        chrome = self.mac.chrome / "Contents/MacOS/Google Chrome"
        chrome.unlink()
        for stage in ("prepare", "open"):
            plan = self.post("local/preview", {"dependencies":True})
            target = (patch.object(local, "run", side_effect=local.Problem("准备失败")) if stage == "prepare"
                      else patch.object(local.deps, "open_installer", side_effect=OSError))
            with target:
                self.post("local/run", {"ticket":plan["ticket"], "maintenance":False,
                                        "package":plan["package"]}, expected=202)
                self.server.thread.join(8)
            self.assertEqual(self.post("local/status")["state"], "failed")
            with patch.object(local.deps, "installed", return_value=True):
                self.assertEqual(self.post("local/status")["state"], "idle")

    def test_managed_installer_consent_and_retention(self):
        host = self.mac
        request = {"dependencies":True}
        chrome = host.chrome / "Contents/MacOS/Google Chrome"
        chrome.unlink()
        plan = self.post("local/preview", request)
        self.assertEqual(plan["package"], local.deps.CHROME)
        self.post("local/run", {"ticket": plan["ticket"], "maintenance": False}, expected=409)
        original = subprocess.run
        opened = []
        def intercept(command, **kwargs):
            if command[0] in ("/usr/bin/xattr", "/usr/bin/open"):
                opened.append(command)
                return subprocess.CompletedProcess(command, 0)
            return original(command, **kwargs)
        with patch.object(local.deps, "fetch", side_effect=lambda _, path: path.write_bytes(b"fixture")) as fetch, \
                patch.object(subprocess, "run", side_effect=intercept):
            self.post("local/run", {"ticket":plan["ticket"], "maintenance":False, "package":plan["package"]}, expected=202)
            self.server.thread.join(8)
            result = self.post("local/status")
            self.assertEqual(result["state"], "action_required")
            self.assertEqual([s["id"] for s in result["steps"]], ["check", "dependencies"])
            self.assertEqual(self.post("local/status"), result)
            self.post("local/preview", request)
            self.assertEqual(fetch.call_count, 1)
        self.assertEqual([args[0] for args in opened], ["/usr/bin/xattr", "/usr/bin/open"])
        self.assertIn("com.apple.quarantine", opened[0])
        artifact = self.directory / "installers/Google Chrome.dmg"
        self.assertEqual(artifact.read_bytes(), b"fixture")
        self.assertEqual(stat.S_IMODE(artifact.stat().st_mode), 0o600)
        with patch.object(local.deps, "fetch", side_effect=lambda _, path: path.write_bytes(b"second")), \
                patch.object(subprocess, "run", side_effect=intercept):
            local.deps.open_installer(local.deps.CHROME, artifact.parent)
        self.assertEqual(Path(opened[-1][-1]).read_bytes(), b"second")
        host.write(chrome, "installed", 0o700)
        self.assertEqual(self.post("local/status"), {"state": "idle"})
        self.deploy("work")
        self.assertEqual(artifact.read_bytes(), b"fixture")

    def test_missing_listener_separate_maintenance_and_reload(self):
        request = self.request_for("sample")
        network = local.clash.NetworkPlan(self.mac.home, 17898, "示例出口", (),
                                          (("profiles.yaml", b"fixture"),), "sensitive text")
        with patch.object(local.clash, "preview_network", return_value=network), \
                patch.object(local.clash, "apply_network") as apply:
            plan = self.post("local/preview", request)
            self.assertTrue(plan["relaunch"])
            self.assertNotIn("示例出口", json.dumps(plan, ensure_ascii=False))
            self.post("local/run", {"ticket": plan["ticket"], "maintenance": False}, expected=409)
            apply.assert_not_called()
            apply.side_effect = local.runtime.SetupError("更新扩展引用前，需退出")
            waiting = self.run_stage(plan)
            self.assertIn("完全退出", waiting["message"])
            self.assertEqual([s["state"] for s in waiting["steps"]], ["complete", "complete", "action_required", "pending"])
            request["resume"] = True
            apply.side_effect = None
            result = self.run_stage(self.post("local/preview", request))
            self.assertIn("重新打开", result["message"])
            self.assertFalse(hosts.envs.managed(self.mac.home, "sample").config.exists())
            self.assertNotIn("示例出口", (self.directory / "status.json").read_text())
        with patch.object(local.clash, "preview_network", return_value=local.clash.NetworkPlan(
                self.mac.home, 17898, "示例出口", (), (), "")):
            plan = self.post("local/preview", request)
            self.assertEqual(plan["action"], "reload")
            self.assertNotIn("ticket", plan)

    def test_reserved_host_ports_and_registration_retry(self):
        request = self.prepare_publish()
        plan = self.post("local/preview", request)
        marker = self.mac.repo / "envs/local/.asvm-owner.json"
        self.mac.write(marker, json.dumps({"ports": {"SSH_LOCAL_PORT": plan["port"]}}))
        self.post("local/preview", request, expected=422)
        marker.unlink()
        with patch.dict(os.environ, REGISTER_FAIL="1"):
            self.assertEqual(self.run_stage(self.post("local/preview", request))["state"], "failed")
        self.assertTrue(hosts.envs.managed(self.mac.home, "work").entry.is_file())
        ticket = self.post("maintenance/preview",dict(name="work",kind="host",remove=False))["ticket"]
        self.post("maintenance/apply",dict(ticket=ticket,confirmed=True))
        self.assertEqual(self.post("local/status")["state"],"failed")
        self.post("terminal",dict(kind="host",name="work",confirmed=True),expected=409)
        self.post("local/link-preview", dict(name="work",restore=False), expected=422)
        self.assertFalse(self.post("local/list")["hosts"][0]["ready"])
        with patch.object(web.acceptance.browser_probe, "measure") as browser:
            with self.assertRaises(hosts.Problem):
                web.acceptance.host_report("work", True)
            browser.assert_not_called()
        again = self.post("local/preview", {"name":"work", "resume":True})
        self.assertEqual(self.run_stage(again)["state"], "complete")

    def test_stopped_vm_legacy_ports_and_guest_only_tunnel(self):
        host = self.mac
        directory = host.home / "DevTools/state/legacy-vm"
        directory.mkdir(mode=0o700, parents=True)
        host.write(directory / "ctl.sh", "fixture", 0o700)
        host.write(directory / "env.sh", 'ENV_NAME=legacy\nSTATE_DIR="$HOME/DevTools/state/legacy-vm"\n'
                   'LIMA_BIN=/fake/bin/limactl\nLIMA_HOME=/fake/lima\nLIMA_INSTANCE=legacy\n'
                   'SSH_LOCAL_PORT=20001\nORCA_PORT=20002\nBROWSER_VNC_PORT=20003\n'
                   'VM_TUNNEL_PORT=17898\nHOST_PROXY_PORT=20004\n')
        reserved = hosts.reserved()
        self.assertTrue(set(range(20001, 20005)) <= reserved)
        self.assertNotIn(17898, reserved)

    def test_recheck_inside_install_lock(self):
        request = self.prepare_publish()
        host = hosts.envs.managed(self.mac.home, "work")
        def replace(*_):
            self.mac.write(host.entry, "foreign")
        with patch.object(local.runtime, "check_proxy", side_effect=replace):
            result = self.run_stage(self.post("local/preview", request))
        self.assertEqual(result["state"], "failed")
        self.assertFalse(host.config.exists())
        self.assertEqual(host.entry.read_text(), "foreign")

    def existing(self, port=20123):
        self.add_listener(port)
        self.network['listeners'][-1].update(name='dedicated')
        self.network['proxy-groups'][0]['icon'] = 'fixture'
        self.network['proxies'][0].update(password='not-for-output')
        self.effective()
        options = self.post('local/access')
        self.assertNotIn('not-for-output', str(options))
        self.assertEqual(len(options['listeners']), 1, options)
        return dict(name='work', listener=options['listeners'][0]['value'], confirmed=True)

    def measure_existing(self, body):
        from ipaddress import IPv4Address
        self.path_probe.side_effect = lambda *a, **k: ('pass', IPv4Address('8.8.8.8') if a[4] is None else True, False)
        return self.post('local/connect', body)

    def confirm_existing(self, plan):
        self.post('local/run', dict(ticket=plan['ticket'], maintenance=False, confirm_exit=plan['egress_ip']), expected=202)
        self.server.thread.join(12)
        self.assertFalse(self.server.thread.is_alive())
        return self.post('local/status')

    def test_external_only_observed_listener_and_confirmed_exit(self):
        self.mac.registry.unlink()
        body = self.existing()
        before = snapshot(self.mac.effective.parent)
        self.post('local/connect', dict(body, confirmed=False), expected=400)
        self.post('local/connect', dict(body, port=20123), expected=400)
        self.post('local/connect', dict(body, listener='20123'), expected=422)
        self.path_probe.assert_not_called()
        runtime = local.runtime
        runtime.check_proxy.assert_not_called()
        plan = self.measure_existing(body)
        self.assertEqual(plan['egress_ip'], '8.8.8.8')
        self.assertNotIn('not-for-output', str(plan))
        self.assertFalse((self.mac.state / 'hosts/work').exists())
        self.post('local/run', dict(ticket=plan['ticket'], maintenance=False), expected=409)
        self.post('local/run', dict(ticket=plan['ticket'], maintenance=False, confirm_exit='1.1.1.1'), expected=409)
        self.assertEqual(self.confirm_existing(plan)['state'], 'complete')
        self.assertEqual(self.path_probe.call_count, 2)
        self.post('local/connect', dict(body, name='other'), expected=422)
        self.assertEqual(snapshot(self.mac.effective.parent), before)
        host = hosts.envs.managed(self.mac.home, 'work')
        self.assertTrue(host.external())
        for path in [host.owner, host.config, *host.state.glob('releases/*/settings.json')]:
            self.assertNotIn('not-for-output',path.read_text())
        self.assertTrue(self.post('local/list')['hosts'][0]['checks']['network'])
        self.assertIn(20123, hosts.host_ports(self.mac.home))
        self.assertEqual(self.post('local/preview', dict(name='work',resume=True))['action'], 'publish')
        env = dict(self.mac.env, PROXY_URL=runtime.proxy_url(20123))
        def launcher():
            return subprocess.run([host.entry, 'status', '--no-network'], env=env, capture_output=True, timeout=10)
        self.assertEqual(launcher().returncode, 0)
        self.network['proxies'][0]['password'] = 'different'
        self.effective()
        self.assertFalse(self.post('local/list')['hosts'][0]['checks']['network'])
        self.assertNotEqual(launcher().returncode, 0)
        self.network['listeners'] = []
        self.effective()
        with patch.object(local.clash, 'preview_network') as write:
            self.post('local/preview', dict(name='work',resume=True), expected=422)
            write.assert_not_called()
        host.launcher.unlink()
        ticket = self.post('maintenance/preview',dict(name='work',kind='host',remove=False))['ticket']
        self.post('maintenance/apply',dict(ticket=ticket,confirmed=True))
        self.assertTrue(host.inspect())
        self.assertFalse(self.post('local/list')['hosts'][0]['checks']['network'])

    def test_external_static_and_live_drift(self):
        body = self.existing(65535)
        listener = self.network['listeners'][0]
        group = self.network['proxy-groups'][0]
        for item, change in [(listener,dict(port=1023)), (listener,dict(type='socks')),
                            (listener,dict(listen='0.0.0.0')), (listener,dict(name='')),
                            (group,dict(type='fallback')), (group,{'include-all':True}),
                            (group,dict(proxies=['无可用节点'])), (group,dict(proxies=['示例节点','DIRECT']))]:
            with self.subTest(change=change), patch.dict(item,change):
                self.effective()
                self.assertFalse(self.post('local/access')['listeners'])
        with patch.dict(listener,port=1024):
            self.effective()
            self.assertTrue(self.post('local/access')['listeners'])
        self.effective()
        self.live.return_value[-1]['示例出口']['all'] = ['示例节点','DIRECT']
        self.post('local/connect',body,expected=422)

    def test_external_can_change_transit_but_not_exit(self):
        self.network['proxies'][0]['dialer-proxy'] = 'transit'
        self.network['proxies'] += [dict(name=name,type='socks5',port=443,server='192.0.2.15') for name in ('a','b')]
        self.network['proxy-groups'].append(dict(name='transit',type='select',proxies=['a','b']))
        body = self.existing()
        self.assertEqual(self.confirm_existing(self.measure_existing(body))['state'],'complete')
        self.live.return_value[-1]['transit']['now'] = 'b'
        self.assertTrue(self.post('local/list')['hosts'][0]['checks']['network'])
        self.live.return_value[-1]['示例出口'].update(now='b', all=['b'])
        self.assertFalse(self.post('local/list')['hosts'][0]['checks']['network'])

    def test_existing_ny_legacy_and_vm_claims_not_offered(self):
        self.original()
        for i, row in enumerate(self.network['listeners']):
            row['name'] = 'claimed-' + str(i)
        self.effective()
        self.assertEqual(self.post('local/access')['listeners'],[])
        body = self.existing(50912)
        self.mac.write(self.mac.repo/'envs/demo/.asvm-owner.json',json.dumps(dict(ports={},host_port=50912)))
        self.post('local/connect',body,expected=422)
        self.path_probe.assert_not_called()

    def test_external_probe_and_publication_reject_stale_evidence(self):
        body = self.existing(65535)
        self.path_probe.assert_not_called()
        self.effective()
        self.path_probe.return_value = ('unknown',None,False)
        self.post('local/connect',body,expected=422)
        plan = self.measure_existing(body)
        with patch.object(hosts, 'reserved', return_value={65535}):
            self.assertNotEqual(self.confirm_existing(plan)['state'],'complete')
        host = hosts.envs.managed(self.mac.home,'work')
        self.assertFalse(host.owner.exists())
        plan = self.measure_existing(body)
        self.network['proxies'][0]['port'] += 1
        self.effective()
        self.assertNotEqual(self.confirm_existing(plan)['state'],'complete')
        self.assertFalse(host.owner.exists())
        self.post('local/connect',body,expected=422)

    def test_double_hop_checks_installation_before_measurement(self):
        (self.mac.chrome / 'Contents/MacOS/Google Chrome').unlink()
        with patch.object(web.egress,'measure') as probe:
            body = dict(env='work', mounts=[], first_hop=dict(type='http',server='8.8.8.8',port=443),
                        landing=dict(type='http',server='1.1.1.1',port=443))
            self.post('local/measure', body, expected=422)
            probe.assert_not_called()

    def test_external_recheck_failure_recover_and_other_name(self):
        body = self.existing()
        plan = self.measure_existing(body)
        self.path_probe.side_effect = None
        self.path_probe.return_value = ('pass',False,False)
        self.assertEqual(self.confirm_existing(plan)['state'],'failed')
        row, = self.post('local/list')['hosts']
        self.assertTrue(row['external'] and row['recover'] and not row['saved'])
        self.assertFalse(row.get('canCancel'))
        self.post('maintenance/preview',dict(kind='reservation',name='work',remove=True),expected=409)
        self.assertNotEqual(self.post('local/preview',self.request_for('another'))['port'],20123)
        self.path_probe.return_value = ('pass',True,False)
        self.assertEqual(self.run_stage(self.post('local/preview',dict(name='work',resume=True)))['state'],'complete')

    def reserve_manual(self, name='work'):
        from vmsetup import network
        if name == 'work':
            self.mac.write(self.mac.subscription.with_name('custom.js'), 'function main(c) { c.listeners = []; return c }')
            self.mac.write(self.mac.registry, self.mac.registry.read_text() +
                           '- {uid: Script, type: script, file: custom.js}\n')
        self.assertTrue(self.post('local/access')['notice'])
        body = dict(env=name, landing=dict(server='192.0.2.10', port=443, type='socks5'),
                    resume=False, subscription=network.catalog()[0]['id'], node='示例节点', mounts=[])
        self.mock(patch.object(web.egress,'measure',side_effect=lambda req:dict(req,
            source_digest=network.node_digest(self.network['proxies'][0]),egress_ip='203.0.113.8',timezone='Europe/Paris')))
        plan = self.post('local/prepare',body)
        self.assertEqual(self.run_stage(plan)['state'],'action_required')
        return plan

    def test_cancel_only_untouched_manual_reservation(self):
        self.reserve_manual()
        before = snapshot(self.mac.effective.parent)
        row, = self.post('local/list')['hosts']
        self.assertTrue(row['canCancel'])
        plan = self.post('maintenance/preview', dict(kind='reservation',name='work',remove=True))
        self.post('maintenance/apply',dict(ticket=plan['ticket'],confirmed=False),expected=409)
        self.post('maintenance/apply',dict(ticket=plan['ticket'],confirmed=True))
        self.assertEqual(snapshot(self.mac.effective.parent),before)
        self.assertFalse(self.post('local/list')['hosts'])
        self.assertEqual(self.post('local/status')['state'],'idle')
        self.assertTrue(list(self.directory.glob('.removed-*/**/owner.json')))
        self.post('maintenance/apply',dict(ticket=plan['ticket'],confirmed=True),expected=409)

    def test_never_cancel_after_manual_edit(self):
        plan = self.reserve_manual()
        ticket = self.post('maintenance/preview', dict(kind='reservation',name='work',remove=True))['ticket']
        self.add_listener(plan['port'])
        self.effective()
        self.post('maintenance/apply',dict(ticket=ticket,confirmed=True),expected=409)
        row, = self.post('local/list')['hosts']
        self.assertFalse(row['canCancel'])
        self.assertEqual(row['port'],plan['port'])
        self.post('local/preview',dict(name='work',resume=True),expected=422)

    def test_link_rechecks_ledger_and_allows_legacy_and_restore(self):
        self.original()
        self.deploy('work')
        action = dict(name='work', restore=False)
        path = self.directory / 'work/status.json'
        ticket = self.post('local/link-preview', action)['ticket']
        path.write_text('{}')
        self.post('local/link', dict(ticket=ticket, confirmed=True), expected=422)
        self.app.assert_not_called()
        self.post('local/link-preview', action, expected=422)
        path.unlink()
        ticket = self.post('local/link-preview', action)['ticket']
        self.post('local/link', dict(ticket=ticket, confirmed=True))
        self.mac.write(path, '{}')
        ticket = self.post('local/link-preview', dict(action, restore=True))['ticket']
        self.post('local/link', dict(ticket=ticket, confirmed=True))

    def test_external_online_sample_rechecks_single_member(self):
        plan = self.measure_existing(self.existing())
        self.assertEqual(self.confirm_existing(plan)['state'], 'complete')
        def sample(home, port, group, pid, expected, *, external=None):
            with patch.dict(self.live.return_value[-1][group], all=['示例节点','DIRECT']):
                check = local.runtime.check_listener(home, port, '/usr/bin/ruby', group, external=external)
                return ('fail', None, False) if check.problem else ('pass', True, False)
        self.path_probe.side_effect = sample
        with patch.object(web.acceptance.browser_probe, 'measure', return_value=None) as browser:
            rows = web.acceptance.host_report('work', True)
            result = {r['title']:r['state'] for r in rows}
            self.assertEqual(result['域名与专用连接'], 'fail')
            self.assertEqual(result['专用代理固定 IPv4'], 'untested')
            browser.assert_not_called()

    def test_external_structure_reports_drift_not_permissions(self):
        self.assertEqual(self.confirm_existing(self.measure_existing(self.existing()))['state'], 'complete')
        host = hosts.envs.managed(self.mac.home, 'work')
        group = self.network['proxy-groups'][0]
        for item, change in [(group,dict(type='fallback')), (group,{'include-all':True}),
                             (group,dict(proxies=['示例节点','DIRECT'])), (self.network['listeners'][0],dict(name=''))]:
            with self.subTest(change=change), patch.dict(item,change):
                self.effective()
                row, = self.post('local/list')['hosts']
                self.assertIs(row['checks']['network'], False)
                self.assertIn('已变化', row['networkMessage'])
                result = subprocess.run([host.entry,'status','--no-network'], env=self.mac.env,
                                        text=True,capture_output=True,timeout=10)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn('已变化', result.stderr)
        self.effective()
        self.mac.effective.chmod(0o666)
        self.assertIn('权限', self.post('local/list')['hosts'][0]['networkMessage'])
        self.mac.effective.unlink()
        self.mac.effective.symlink_to(self.mac.subscription)
        self.assertIn('权限', self.post('local/list')['hosts'][0]['networkMessage'])

    def test_cancel_two_manual_reservations_newest_first(self):
        self.reserve_manual()
        self.reserve_manual('other')
        for name in ('other','work'):
            request = dict(kind='reservation', name=name, remove=True)
            self.assertTrue(next(r for r in self.post('local/list')['hosts'] if r['name']==name)['canCancel'])
            ticket = self.post('maintenance/preview',request)['ticket']
            if name == 'work':
                latest = self.directory / 'status.json'
                self.mac.write(latest, '{}')
                self.post('maintenance/apply',dict(ticket=ticket,confirmed=True),expected=409)
                self.post('maintenance/preview',request,expected=409)
                latest.unlink()
                ticket = self.post('maintenance/preview',request)['ticket']
            self.post('maintenance/apply',dict(ticket=ticket,confirmed=True))
        self.assertFalse(self.post('local/list')['hosts'])

    def test_access_tun_and_port_conflicts(self):
        self.network['listeners'].append(dict(type='tun',name='system'))
        self.existing()
        row = self.network['listeners'][0]
        for change in (dict(type='unknown'),dict(type='mixed'),dict(port='broken'),dict(port='20123-')):
            with self.subTest(change=change), patch.dict(row,change):
                self.effective()
                self.post('local/access',expected=422)
        with patch.dict(row,type='mixed',port='20122-20123'):
            self.effective()
            self.assertFalse(self.post('local/access')['listeners'])

    def test_optional_legacy_ports_only(self):
        folder = self.mac.home / 'DevTools/state/legacy-vm'
        folder.mkdir(mode=0o700,parents=True)
        self.mac.write(folder/'ctl.sh','fixture',0o700)
        config = ('ENV_NAME=legacy\nSTATE_DIR="$HOME/DevTools/state/legacy-vm"\n'
                  'LIMA_BIN=/fake/bin/limactl\nLIMA_HOME=/fake/lima\nLIMA_INSTANCE=legacy\n'
                  'SSH_LOCAL_PORT=""\nORCA_PORT=""\nBROWSER_VNC_PORT=20003\nHOST_PROXY_PORT=20004\n')
        self.mac.write(folder/'env.sh',config)
        self.existing()
        self.assertTrue({20003,20004} <= hosts.reserved())
        for before,after in [('20003','""'),('20004','""'),('ORCA_PORT=""','ORCA_PORT=broken')]:
            self.mac.write(folder/'env.sh',config.replace(before,after))
            self.post('local/access',expected=422)

    def test_access_explains_shadowed_rules(self):
        self.network['rules'].insert(0,'MATCH,DIRECT')
        self.effective()
        access = self.post('local/access')
        self.assertFalse(access['rules'])
        self.assertTrue(access.get('ruleOrder'))
        self.network['rules'] = [r.replace(',REJECT', ',REJECT-DROP') for r in self.network['rules']]
        self.effective()
        access = self.post('local/access')
        self.assertFalse(access['rules'])
        self.assertTrue(access['ruleOrder'])
