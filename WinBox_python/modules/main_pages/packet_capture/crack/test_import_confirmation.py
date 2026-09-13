"""导入页面确认分支，不读取用户文件或启动计算任务。"""

import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

from modules.crack_services.capture_import_warning import CaptureImportWarning
from .crack_page import CrackPage


class ImportConfirmationTests(unittest.TestCase):
    def test_confirm_and_skip_uncertain_inputs(self):
        warning = CaptureImportWarning("fixture", (1, 2, 3, 4))
        prepared = ((("fixture.cap", ""),), (), {"fixture.cap": "fixture"}, (),
                    {"fixture.cap": warning}, {})
        for accepted in (False, True):
            host = SimpleNamespace(service=Mock())
            with patch("modules.common_widgets.common_dialogs.ConfirmDialog") as confirm, \
                    patch("modules.common_widgets.common_dialogs.MessageDialog") as message:
                confirm.return_value.Accepted = 1
                confirm.return_value.exec.return_value = int(accepted)
                CrackPage._import_prepared(host, prepared)
                self.assertEqual(confirm.call_args.kwargs["yes_text"], "仍要导入")
                message.assert_not_called()
                host.service.finish_import_preparation.assert_called_once_with(
                    prepared, {}, True, unverified_paths=("fixture.cap",) if accepted else ())

    def test_unusable_input_explained_without_offering_force(self):
        prepared = ((("empty.cap", ""),), (), {"empty.cap": None}, (),
                    {"empty.cap": "缺少必要数据。"}, {})
        host = SimpleNamespace(service=Mock())
        with patch("modules.common_widgets.common_dialogs.ConfirmDialog") as confirm, \
                patch("modules.common_widgets.common_dialogs.MessageDialog") as message:
            CrackPage._import_prepared(host, prepared)
            confirm.assert_not_called()
            message.assert_called_once()
            self.assertIn("缺少必要数据", message.call_args.args[1])

    def test_uncertain_hidden_name_confirmation_cancellation(self):
        warning = CaptureImportWarning("", (1, 2, 3, 4))
        prepared = ((("hidden.cap", ""),), (), {"hidden.cap": ""}, (),
                    {"hidden.cap": warning}, {})
        host = SimpleNamespace(service=Mock())
        with patch("modules.common_widgets.common_dialogs.ConfirmDialog") as confirm, \
                patch("modules.main_pages.packet_capture.crack.ssid_dialog.SsidConfirmDialog") as ssid:
            confirm.return_value.Accepted = 1
            confirm.return_value.exec.return_value = 1
            ssid.return_value.Accepted = 1
            ssid.return_value.exec.return_value = 0
            CrackPage._import_prepared(host, prepared)
            self.assertIsInstance(ssid.call_args.kwargs["diagnostics"]["hidden.cap"], str)
            host.service.finish_import_preparation.assert_called_once_with(
                prepared, {}, False, unverified_paths=("hidden.cap",))


if __name__ == "__main__":
    unittest.main()
