"""公共防火墙差异写入、按需刷新与真实验证的离线回归。"""
from contextlib import ExitStack, nullcontext
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import MagicMock, patch

from modules.platform_services import local_gpo_firewall as gpo
from modules.platform_services import windows_firewall as firewall


class FirewallDeltaTests(unittest.TestCase):
    def setUp(self):
        self.owner = 'update:fixture'
        self.rule = {'name': 'fixture', 'program': Path(sys.executable).resolve()}
        self.other = {'name': 'old', 'program': self.rule['program'].with_name('old.exe')}

    def values(self, rules, owner=None):
        return [(str(i), gpo._rule_value(r['program'], r['name'], owner or self.owner))
                for i, r in enumerate(rules)]

    def test_unchanged_update_rules_keep_guids(self):
        self.assertEqual(gpo._source_update(self.values([self.rule]), [self.rule], self.owner, 'ensure'), ([], [], []))

    def test_only_stale_path_deleted_and_missing_path_added(self):
        values = self.values([self.rule, self.other]) + [('foreign', self.values([self.other], 'update:other')[0][1])]
        deletes, adds, removed = gpo._source_update(values, [self.rule], self.owner, 'ensure')
        self.assertEqual(deletes, ['1'])
        self.assertFalse(adds)
        self.assertEqual(removed, [self.other])
        deletes, adds, removed = gpo._source_update(self.values([self.rule]), [self.rule, self.other], self.owner, 'ensure')
        self.assertFalse(deletes)
        self.assertEqual(len(adds), 1)
        self.assertIn('Name=old|', adds[0][1])

    def test_duplicate_and_constrained_rules_are_repaired(self):
        deletes, adds, _ = gpo._source_update(self.values([self.rule, self.rule]), [self.rule], self.owner, 'ensure')
        self.assertEqual(deletes, ['1'])
        self.assertFalse(adds)
        for change in ('Action=Block', 'Active=FALSE', 'Dir=In', 'Protocol=6', 'Profile=Public'):
            value = self.values([self.rule])[0][1]
            if '=' in change and change.split('=')[0] in ('Action', 'Active', 'Dir'):
                field = change.split('=')[0]
                value = value.replace(field + '=' + gpo._fields(value)[field], change)
            else:
                value += change + '|'
            deletes, adds, _ = gpo._source_update([('bad', value)], [self.rule], self.owner, 'ensure')
            self.assertEqual(deletes, ['bad'])
            self.assertEqual(len(adds), 1)

    def run_request(self, *, changed=False, active=True, legacy=False, removed=None, operation='ensure', error=None, refresh_error=None, verify_error=None, refresh_code=0):
        with ExitStack() as stack:
            stack.enter_context(patch.object(gpo, '_normalize_request', return_value=(self.owner, [self.rule])))
            stack.enter_context(patch.object(gpo, '_policy_mutex', return_value=nullcontext()))
            policy = MagicMock()
            stack.enter_context(patch.object(gpo, 'LocalGroupPolicy', return_value=policy))
            stack.enter_context(patch.object(gpo, '_source_update', return_value=(['old'] if changed else [], [], removed or [])))
            stack.enter_context(patch.object(gpo, '_cleanup_legacy_policy_results', return_value=legacy))
            stack.enter_context(patch.object(gpo, '_cleanup_legacy_local_rules'))
            live = stack.enter_context(patch.object(gpo, '_active_matches', return_value=active, side_effect=error))
            refresh = stack.enter_context(patch.object(gpo.subprocess, 'run', return_value=subprocess.CompletedProcess([], refresh_code), side_effect=refresh_error))
            verify = stack.enter_context(patch.object(gpo, '_verify_active', side_effect=verify_error))
            receipt = stack.enter_context(patch.object(gpo, '_record_verified_rules'))
            self.last_refresh, self.last_receipt = refresh, receipt
            result = gpo.apply_request({'operation': operation})
            return result, policy.__enter__.return_value, live, refresh, verify, receipt

    def test_no_change_checks_live_without_save_or_refresh(self):
        result, policy, live, refresh, verify, receipt = self.run_request()
        policy.save.assert_not_called()
        policy.replace.assert_not_called()
        live.assert_called_once_with([self.rule], self.owner, absent=False)
        refresh.assert_not_called()
        verify.assert_not_called()
        receipt.assert_called_once()
        self.assertFalse(result['refreshed'])
        self.assertEqual(result['count'], 0)
        self.assertTrue({'mutex_wait', 'source_read_diff', 'source_save', 'active_check', 'policy_refresh', 'active_verify'} <= set(result['timings']))
        self.assertTrue(all(value >= 0 for value in result['timings'].values()))

    def test_missing_active_refreshes_once_without_rewriting_source(self):
        result, policy, live, refresh, verify, receipt = self.run_request(active=False)
        policy.save.assert_not_called()
        refresh.assert_called_once()
        verify.assert_called_once_with([self.rule], self.owner)
        self.assertTrue(result['refreshed'])

    def test_changed_source_refreshes_once_and_checks_removed_path(self):
        result, policy, live, refresh, verify, receipt = self.run_request(changed=True, removed=[self.other])
        policy.save.assert_called_once()
        live.assert_not_called()
        refresh.assert_called_once()
        self.assertEqual(verify.call_count, 2)
        verify.assert_any_call([self.other], self.owner, absent=True)

    def test_legacy_runtime_cleanup_requires_refresh(self):
        result, policy, live, refresh, verify, receipt = self.run_request(legacy=True)
        refresh.assert_called_once()
        policy.save.assert_not_called()
        verify.assert_called_once()

    def test_query_error_is_not_missing_and_does_not_trigger_refresh(self):
        with self.assertRaises(PermissionError) as error:
            self.run_request(error=PermissionError('fixture'))
        self.last_refresh.assert_not_called()
        self.last_receipt.assert_not_called()
        self.assertIn('active_check', error.exception.firewall_timings)

    def test_failed_refresh_or_verification_never_writes_receipt(self):
        cases = (
            {'refresh_code': 1},
            {'refresh_error': subprocess.TimeoutExpired('gpupdate.exe', 120)},
            {'verify_error': OSError('fixture')},
        )
        for options in cases:
            with self.subTest(options=options):
                with self.assertRaises((OSError, subprocess.TimeoutExpired)) as error:
                    self.run_request(changed=True, **options)
                self.last_receipt.assert_not_called()
                self.last_refresh.assert_called_once()
                self.assertIn('policy_refresh', error.exception.firewall_timings)

    def test_missing_source_but_stale_active_rule_is_verified_after_refresh(self):
        result, policy, live, refresh, verify, receipt = self.run_request(active=False, operation='remove')
        verify.assert_called_once_with([self.rule], self.owner, absent=True)
        receipt.assert_not_called()
        refresh.assert_called_once()

    def test_worker_preserves_failed_stage_timings(self):
        from modules.platform_services import firewall_session_worker as worker
        failure = OSError('fixture')
        failure.firewall_timings = {'policy_refresh': 1.25}
        request = {'operation': 'ensure', 'owner': self.owner,
                   'rules': [{'name': 'fixture', 'program': str(self.rule['program'])}]}
        with patch.object(worker, 'receive_json', side_effect=[request, EOFError()]), patch.object(worker, 'send_json') as send:
            worker.serve_connection(MagicMock(), apply=MagicMock(side_effect=failure))
        self.assertFalse(send.call_args.args[1]['success'])
        self.assertEqual(send.call_args.args[1]['timings'], {'policy_refresh': 1.25})

    def test_removal_verifies_absence(self):
        result, policy, live, refresh, verify, receipt = self.run_request(changed=True, removed=[self.rule], operation='remove')
        verify.assert_called_once_with([self.rule], self.owner, absent=True)
        receipt.assert_not_called()
        refresh.assert_called_once()

    def test_timings_are_diagnostics_only(self):
        diagnostics = []
        with patch.object(firewall, 'run_elevated_request', return_value={
            'success': True, 'count': 0, 'refreshed': False, 'timings': {'policy_refresh': 0.0, 'active_check': 1.25}
        }):
            messages = firewall.ensure_persistent_allow_rules([sys.executable], owner=self.owner, diagnostics=diagnostics)
        self.assertTrue(any('1.250' in message for message in diagnostics))
        self.assertTrue(any('0.000' in message for message in diagnostics))
        self.assertEqual(messages, ['防火墙规则已确认生效。'])

    def test_update_logs_details_without_showing_them(self):
        from modules.update_services.firewall_rules import apply_firewall_rules
        for success in (True, False):
            with self.subTest(success=success), tempfile.TemporaryDirectory() as temporary:
                log = Path(temporary) / 'update.log'
                config = {'add_firewall_rules': True, 'firewall_rule_paths': [sys.executable], '_update_log_path': str(log)}
                result = {'success': success, 'error': 'fixture failure', 'count': 0, 'refreshed': False,
                          'timings': {'active_check': 1.25}, 'warnings': ['fixture warning']}
                with patch.object(firewall, 'run_elevated_request', return_value=result):
                    ok, messages = apply_firewall_rules(config, [], 'fixture')
                self.assertEqual(ok, success)
                text = log.read_text(encoding='utf-8')
                self.assertIn('1.250', text)
                self.assertIn('update:fixture', text)
                self.assertIn(str(Path(sys.executable).resolve()), text)
                self.assertFalse(any('1.250' in message or 'LocalGPO' in message or 'update:fixture' in message for message in messages))
                if success:
                    self.assertIn('fixture warning', messages)
                    self.assertIn('新增 0', text)
                else:
                    self.assertTrue(any('fixture failure' in message for message in messages))


if __name__ == '__main__':
    unittest.main()
