"""整份副本排除、逐文件提示和完成名单回归；仅操作临时合成字典。"""

from collections import Counter
from dataclasses import replace
import json
from pathlib import Path
import tempfile
from threading import Event
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from PySide6.QtCore import QCoreApplication, QObject

from . import wordlist_partition_engine as partition
from . import wordlist_partition_input as intake
from .wordlist_operations import WordlistRequest, WordlistCancelled, run_wordlist_operation
from .wordlist_tools_service import WordlistToolsService, _WordlistWorker, _log_wordlist_milestones


class DuplicateSkipTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.first, self.copy, self.other = (self.root / name for name in ('first.txt', 'copy.txt', 'other.txt'))
        self.data = b'abcdefgh\nabcdefgh\nshort\n'
        self.first.write_bytes(self.data)
        self.copy.write_bytes(self.data)
        self.other.write_bytes(b'abcdefgh\nijklmnop\n')

    def request(self, save=True, operation='auto'):
        import uuid
        output = self.root / uuid.uuid4().hex
        return WordlistRequest(operation, tuple(map(str, (self.first, self.copy, self.other))), str(output),
            memory_mb=16, save_removed=save, filter_length=True,
            resume_dir=str(output / ('.wordlist-resume-' + uuid.uuid4().hex)))

    def test_duplicates_never_enter_reader_or_any_output_with_audit_on_or_off(self):
        for save in (False, True):
            for operation in ('auto', 'merge'):
                with self.subTest(save=save, operation=operation):
                    paths, messages = [], []
                    original = intake.raw_records
                    def read(item, *args):
                        paths.append(item[0])
                        return original(item, *args)
                    with patch.object(intake, 'raw_records', read):
                        result = run_wordlist_operation(self.request(save, operation), None, messages.append)
                    self.assertEqual(paths, [self.first, self.other])
                    self.assertEqual(result['duplicate_sources'], [dict(path=str(self.copy), duplicate_of=str(self.first))])
                    self.assertEqual(result['input_lines'], 5)
                    self.assertEqual(result['input_bytes'], self.first.stat().st_size + self.other.stat().st_size)
                    self.assertEqual(result['duplicate_lines'], 2)
                    self.assertEqual(result['filtered_lines'], 1)
                    self.assertEqual(len(result['files']), 2 if operation == 'auto' else 1)
                    self.assertEqual(len(result['duplicate_files_output']), 2 if save else 0)
                    self.assertFalse(any('copy' in path.name for path in Path(result['output_dir']).rglob('*')))
                    starts = [row['milestone'] for row in messages if row.get('milestone', {}).get('event') == 'source_started']
                    self.assertEqual([row['source'] for row in starts], list(map(str, paths)))
                    self.assertEqual([(row['ordinal'], row['total']) for row in starts], [(1, 2), (2, 2)])
                    self.assertEqual(sum(row.get('milestone', {}).get('event') == 'duplicate_check_started' for row in messages), 1)
                    completed = [row['source_result']['source'] for row in messages if 'source_result' in row]
                    self.assertEqual(completed, list(map(str, paths)))
        self.assertEqual(self.copy.read_bytes(), self.data)

    def test_duplicate_list_and_skip_plan_survive_pause_and_resume(self):
        request = self.request()
        event = Event()
        def pause(payload):
            if payload.get('milestone', {}).get('event') == 'source_started':
                event.set()
        with self.assertRaises(WordlistCancelled):
            run_wordlist_operation(request, event, pause)
        saved = json.loads((Path(request.resume_dir) / 'partition.json').read_text(encoding='utf-8'))
        self.assertEqual([row[0] for row in saved['plan']], [0, 2])
        with patch.object(partition, 'unique_sources', side_effect=AssertionError('must reuse saved plan')):
            result = run_wordlist_operation(request, None, None)
        self.assertEqual(result['duplicate_sources'], saved['duplicate_sources'])
        self.assertEqual(result['input_lines'], 5)

    def test_old_audit_checkpoint_keeps_its_frozen_semantics(self):
        request = self.request()
        original = partition._new_state
        def old_state(*args):
            state = original(*args)
            state.pop('duplicate_policy')
            state.pop('duplicate_sources')
            state['plan'] = [[0, 1, False], [1, 1, True], [2, 1, False]]
            state['read_total'] += self.copy.stat().st_size
            state['counts']['skipped_input_bytes'] = 0
            return state
        with patch.object(partition, '_new_state', old_state):
            result = run_wordlist_operation(request, None, None)
        self.assertEqual(result['input_lines'], 8)
        self.assertEqual(len(result['duplicate_files_output']), 3)
        self.assertNotIn('duplicate_sources', result)
        self.assertIn('旧版', result['recovery_note'])

    def test_fast_file_events_are_drained_once_without_losing_latest_progress(self):
        worker = _WordlistWorker(self.request(), None)
        worker._deliver_progress(dict(current=25, total=100, detail='working'))
        for index in range(100):
            worker._deliver_progress(dict(milestone=dict(event='source_started', source=f'{index}.txt', ordinal=index + 1, total=100)))
        service = SimpleNamespace(log=Mock())
        payload = worker.take_progress()
        self.assertEqual(payload['current'], 25)
        _log_wordlist_milestones(service, worker, payload)
        _log_wordlist_milestones(service, worker, worker.take_progress())
        self.assertEqual(service.log.call_count, 100)
        self.assertIn('99.txt', service.log.call_args.args[0])

    def test_completed_duplicates_emit_notice_even_with_power_countdown(self):
        app = QCoreApplication.instance() or QCoreApplication([])
        result = run_wordlist_operation(self.request(), None, None)
        for countdown in (False, True):
            owner = QObject()
            owner.completion_action = SimpleNamespace(start=Mock(), source='wordlist', deadline=123 if countdown else None)
            owner.taskFinishedNotice = Mock()
            service = WordlistToolsService(owner)
            worker = _WordlistWorker(replace(self.request(), resume_dir=''), service)
            worker.result = result
            service._worker = worker
            service._snapshot['state'] = 'running'
            service._on_finished()
            owner.taskFinishedNotice.emit.assert_called_once()
            notice = owner.taskFinishedNotice.emit.call_args.args[1]
            self.assertIn(str(self.copy), notice)
            self.assertIn(str(self.first), notice)
            self.assertIn('原始文件未删除', notice)
            owner.deleteLater()
        app.processEvents()


if __name__ == '__main__':
    unittest.main()
