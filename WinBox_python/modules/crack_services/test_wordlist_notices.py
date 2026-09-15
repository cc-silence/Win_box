"""完成通知仅报告真正丢弃的编码异常行，不为兼容成功弹窗。"""

from threading import Event
from types import SimpleNamespace
import unittest
from unittest.mock import Mock

from .wordlist_tools_service import WordlistToolsService
from .wordlist_operations import WordlistRequest, _filtered
from modules.config_services.capture_settings_manager import CaptureSettingsManager


class WordlistNoticeTests(unittest.TestCase):
    def finish(self, skipped=0, unavailable=False):
        """合成完成结果调用真实结束逻辑，不启动线程或写用户配置。"""
        result = dict(input_lines=5, output_lines=5-skipped, removed_lines=skipped,
                      elapsed_seconds=1, files=['out.txt'], skipped_lines=skipped,
                      legacy_lines=4, line_issues={
                          'compatible.txt': dict(skipped_lines=0, legacy_lines=4, sample_lines=[])})
        if skipped:
            result['line_issues']['bad.txt'] = dict(skipped_lines=skipped, legacy_lines=0, sample_lines=[3])
        if unavailable:
            result['skipped_sources'] = [dict(path='missing.txt', reason='missing')]
        worker = SimpleNamespace(request=SimpleNamespace(operation='auto'), take_progress=lambda: {},
                                 cancelled=False, cancel=Event(), error='', pause_requested=False,
                                 result=result, deleteLater=Mock())
        owner = SimpleNamespace(completion_action=SimpleNamespace(start=Mock(), source='', deadline=None),
                                taskFinishedNotice=Mock())
        snapshot = {}
        service = SimpleNamespace(_worker=worker, _snapshot=snapshot, snapshot=snapshot,
                                  _shutting_down=False, has_resume=False, log=Mock(), preferences={},
                                  snapshotChanged=Mock(), activityChanged=Mock(), _owner=owner)
        WordlistToolsService._on_finished(service)
        warnings = [call.args[0] for call in service.log.call_args_list
                    if len(call.args) > 1 and call.args[1] == 'warning']
        return service, warnings

    def test_compatible_only_does_not_warn_or_notify(self):
        service, warnings = self.finish()
        self.assertEqual(warnings, [])
        service._owner.taskFinishedNotice.emit.assert_not_called()
        self.assertEqual(service._snapshot['result']['legacy_lines'], 4)

    def test_mixed_result_only_lists_actual_skipped_sources(self):
        service, warnings = self.finish(skipped=1)
        service._owner.taskFinishedNotice.emit.assert_called_once()
        self.assertIn('bad.txt', '\n'.join(warnings))
        self.assertNotIn('compatible.txt', '\n'.join(warnings))
        self.assertNotIn('GB18030', '\n'.join(warnings))

    def test_missing_source_notice_still_emitted(self):
        service, warnings = self.finish(unavailable=True)
        service._owner.taskFinishedNotice.emit.assert_called_once()
        self.assertIn('missing.txt', '\n'.join(warnings))

    def test_default_length_limits_include_8_and_64(self):
        preferences = CaptureSettingsManager.normalize_wordlist_tools({})
        self.assertEqual((preferences['min_length'], preferences['max_length']), (8, 64))
        request = WordlistRequest('auto', (), filter_length=True)
        for length in (7, 8, 63, 64, 65):
            self.assertEqual(_filtered(b'a' * length, request, 'fixture.txt', 1), length in (7, 65))


if __name__ == '__main__':
    unittest.main()
