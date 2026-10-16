"""Offline shared-radio grouping and target-only PCAP tests."""
import tempfile, unittest
from pathlib import Path
from threading import Event
from dataclasses import replace
from unittest.mock import Mock, patch
from types import SimpleNamespace
from .test_auto_handshake import point
from .test_result_policy import packet, pcap
from .test_handshake_batch_contract import BatchContractTests, saved
from .openwrt.channel_capture import group_channel_targets, split_channel_cap
from .openwrt.result_converter import analyze_handshake_cap
from .openwrt.handshake_capture import OpenWrtHandshakeCapture

class ChannelTests(unittest.TestCase):
    def test_groups_keep_band_channel_and_order(self):
        a,b,c,d=point(1),point(2,channel=11),point(3),point(4,channel=36,band='5G')
        self.assertEqual(group_channel_targets((a,b,c,d)),((a,c),(b,),(d,)))
        with self.assertRaises(ValueError):group_channel_targets((point(channel=36,band='2.4G'),))

    def test_split_keeps_only_target_and_valid_combinations(self):
        a,b=point(1),point(3)
        def change_ap(frame,index):
            return frame.replace(bytes.fromhex('020000000001'),bytes.fromhex(f'0200000000{index:02x}'))
        data=pcap(packet(1),packet(2),change_ap(packet(1),3),change_ap(packet(1),4),change_ap(packet(2),4))
        with tempfile.TemporaryDirectory() as directory:
            source=Path(directory)/'all.cap';source.write_bytes(data)
            paths=split_channel_cap(source,(a,b))
            self.assertEqual(analyze_handshake_cap(paths[a.bssid],a.bssid)[0].status,'m1m2')
            self.assertEqual(analyze_handshake_cap(paths[b.bssid],b.bssid)[0].status,'partial')
            self.assertEqual(analyze_handshake_cap(paths[a.bssid],point(4).bssid)[0].status,'none')
            self.assertEqual(analyze_handshake_cap(paths[b.bssid],a.bssid)[0].status,'none')

    def test_cancel_and_broken_tail_remove_owned_outputs(self):
        with tempfile.TemporaryDirectory() as directory:
            source=Path(directory)/'all.cap';source.write_bytes(pcap(packet(1))+bytes.fromhex('0000000000000000ffffff7fffffffff'))
            with self.assertRaises(ValueError):split_channel_cap(source,(point(),))
            self.assertEqual(list(Path(directory).iterdir()),[source])
            source.write_bytes(pcap(packet(1),packet(2))+b'x')
            paths,tail=split_channel_cap(source,(point(),),with_metadata=True)
            self.assertTrue(tail);self.assertEqual(analyze_handshake_cap(paths[point().bssid])[0].status,'m1m2')
            for path in paths.values():path.unlink()
            source.write_bytes(pcap(packet(1)));event=Event();event.set()
            with self.assertRaises(InterruptedError):split_channel_cap(source,(point(),),event)
            self.assertEqual(list(Path(directory).iterdir()),[source])

    def test_one_capture_process_for_two_targets(self):
        with tempfile.TemporaryDirectory() as directory:
            workspace=SimpleNamespace(local_dir=Path(directory),remote_dir='/tmp/owned')
            runner=Mock();runner.run.return_value=SimpleNamespace(exit_code=0)
            processes=Mock();processes.is_running.return_value=True
            capture=OpenWrtHandshakeCapture(runner,processes);capture._verify_tuned_channel=Mock()
            manager=Mock();manager.download_atomic.side_effect=lambda remote,local,event:Path(local).write_bytes(pcap(packet(1),packet(2)))
            # Final analysis happens after one bounded shared capture interval.
            with patch('modules.capture_services.openwrt.handshake_capture.time.monotonic',side_effect=[0,6]),patch('modules.capture_services.openwrt.handshake_capture.time.sleep'):
                results=capture.capture_passive(workspace,'wbmon','session',point(),5,manager,group_targets=(point(),point(3)))
            processes.start.assert_called_once();processes.stop.assert_called_once()
            command=processes.start.call_args.args[1]
            self.assertIn('--channel 6',command);self.assertNotIn('--bssid',command)
            self.assertEqual([r.verdict for r in results],['m1m2','none'])
            self.assertFalse((Path(directory)/'handshake.cap').exists())

class GroupBatchTests(BatchContractTests):
    def setUp(self):
        super().setUp()
        capacity = patch("modules.capture_services.openwrt.capture_capacity.read_target_capacity", return_value=8)
        capacity.start()
        self.addCleanup(capacity.stop)

    def test_shared_group_and_other_channel_dispatch(self):
        targets=(point(),point(2),point(3,channel=11))
        self.backend._capture_single_handshake.side_effect=[((saved(1),False),(saved(2),False)),(saved(3),False)]
        batch=self.run_batch(targets,group_same_channel=True)
        self.assertEqual(len(batch.results),3)
        self.assertEqual(self.backend._capture_single_handshake.call_count,2)
        self.assertEqual(self.backend._capture_single_handshake.call_args_list[0].kwargs['group_targets'],targets[:2])

    def test_cancel_after_first_callback_retains_all_saved_group_results(self):
        self.backend._capture_single_handshake.return_value=((saved(1),False),(saved(2),False))
        result=self.run_batch((point(),point(2)),group_same_channel=True,target_callback=lambda entry:self.event.set())
        self.assertTrue(result.cancelled);self.assertEqual(len(result.results),2)

