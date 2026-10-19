"""防火墙收尾回归；全部写规则、刷新策略和查询操作均使用模拟对象。"""
from contextlib import ExitStack, nullcontext
from pathlib import Path
import subprocess
import sys
import unittest
from unittest.mock import MagicMock, patch

from modules.platform_services import local_gpo_firewall as gpo
from modules.platform_services import windows_firewall as firewall
from modules.update_services.firewall_rules import apply_firewall_rules


class FirewallFinalizeTests(unittest.TestCase):
    def setUp(self):
        self.rules = [{"name": "fixture", "program": Path(sys.executable).resolve()}]

    def apply_with_mocks(self, cleanup_error=None, verify_error=None):
        stack = ExitStack()
        self.addCleanup(stack.close)
        stack.enter_context(patch.object(gpo, "_normalize_request", return_value=("update:fixture", self.rules)))
        stack.enter_context(patch.object(gpo, "_policy_mutex", return_value=nullcontext()))
        stack.enter_context(patch.object(gpo, "LocalGroupPolicy", return_value=MagicMock()))
        stack.enter_context(patch.object(gpo, "_source_update", return_value=([], [("name", "value")], [])))
        stack.enter_context(patch.object(gpo, "_cleanup_legacy_policy_results"))
        stack.enter_context(patch.object(gpo.subprocess, "run", return_value=subprocess.CompletedProcess([], 0)))
        stack.enter_context(patch.object(gpo, "_cleanup_legacy_local_rules", side_effect=cleanup_error))
        stack.enter_context(patch("logging.Logger.warning"))
        verify = stack.enter_context(patch.object(gpo, "_verify_active", side_effect=verify_error))
        receipt = stack.enter_context(patch.object(gpo, "_record_verified_rules"))
        return verify, receipt

    def test_old_cleanup_timeout_does_not_skip_effective_verification(self):
        verify, receipt = self.apply_with_mocks(cleanup_error=TimeoutError("fixture"))
        result = gpo.apply_request({"operation": "ensure"})
        self.assertTrue(result["success"])
        self.assertTrue(result["warnings"])
        verify.assert_called_once_with(self.rules, "update:fixture")
        receipt.assert_called_once_with(self.rules, "update:fixture")

    def test_actual_verification_failure_still_fails_and_never_creates_receipt(self):
        verify, receipt = self.apply_with_mocks(cleanup_error=TimeoutError("fixture"),
                                               verify_error=OSError("verification failed"))
        with self.assertRaises(OSError):
            gpo.apply_request({"operation": "ensure"})
        verify.assert_called_once()
        receipt.assert_not_called()

    def test_cleanup_uses_com_and_exact_ownership_group_and_program(self):
        with patch.object(gpo, "_powershell_json", return_value=[]) as query:
            gpo._cleanup_legacy_local_rules(self.rules)
        script = query.call_args.args[0]
        self.assertIn("HNetCfg.FwPolicy2", script)
        self.assertIn("WinBox Temporary Network Access", script)
        self.assertIn("$paths -icontains $rule.ApplicationName", script)
        self.assertIn("FinalReleaseComObject", script)
        self.assertNotIn("Get-NetFirewall", script)
        self.assertEqual(query.call_args.kwargs["timeout"], 15)

    def test_active_query_is_targeted_and_access_errors_not_treated_as_absence(self):
        with patch.object(gpo, "_powershell_json", return_value=[]) as query:
            self.assertEqual(gpo._active_rules(["fixture"]), [])
        script = query.call_args.args[0]
        self.assertIn("-PolicyStore ActiveStore -DisplayName $names", script)
        self.assertIn("ObjectNotFound", script)
        self.assertIn("throw $failure", script)
        self.assertIn("$names -contains $_.DisplayName", script)

    def test_timeout_message_does_not_dump_encoded_command(self):
        with patch.object(gpo.subprocess, "run", side_effect=subprocess.TimeoutExpired(
            ["powershell", "-EncodedCommand", "fixture encoded payload"], 45
        )), patch("logging.Logger.warning"):
            with self.assertRaises(TimeoutError) as error:
                gpo._powershell_json("fixture", stage="fixture stage")
        self.assertIn("fixture stage", str(error.exception))
        self.assertNotIn("EncodedCommand", str(error.exception))
        self.assertNotIn("payload", str(error.exception))

    def test_update_rules_without_receipt_must_reverify(self):
        with patch.object(firewall, "check_rules", return_value={"success": True}), patch.object(
            firewall, "verified_rules_unchanged", return_value=False
        ), patch.object(firewall, "run_elevated_request", return_value={"success": True}) as elevate:
            firewall.ensure_persistent_allow_rules([sys.executable], owner="update:fixture")
        elevate.assert_called_once()

    def test_unchanged_verified_update_rules_still_check_live_state(self):
        with patch.object(firewall, "check_rules", return_value={"success": True}), patch.object(
            firewall, "verified_rules_unchanged", return_value=True
        ), patch.object(firewall, "run_elevated_request", return_value={"success": True}) as elevate:
            firewall.ensure_persistent_allow_rules([sys.executable], owner="update:fixture")
        elevate.assert_called_once()

    def test_cleanup_warning_is_visible_without_false_update_failure(self):
        config = {"add_firewall_rules": True, "firewall_rule_paths": [sys.executable]}
        with patch.object(firewall, "check_rules", return_value={"success": False}), patch.object(
            firewall, "run_elevated_request", return_value={
                "success": True, "warnings": ["旧临时规则清理未完成，已保留。"]
            }
        ):
            success, messages = apply_firewall_rules(config, [], "fixture")
        self.assertTrue(success)
        self.assertTrue(any("旧临时" in message for message in messages))


if __name__ == "__main__":
    unittest.main()
