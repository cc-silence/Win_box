"""信号导出的离线回归，仅写入测试临时目录。"""
import csv
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from threading import Event
from unittest.mock import patch
from xml.etree import ElementTree as ET
from zipfile import ZipFile

from .openwrt.models import AccessPointInfo, ClientInfo
from .signal_list_export import export_signal_list, HEADERS


def points():
    return (
        AccessPointInfo('00:00:00:00:00:01', 'weak', -85, selected=True),
        AccessPointInfo('00:00:00:00:00:02', '=中文<&"', -40, clients=(ClientInfo('01'),), channel=11),
        AccessPointInfo('00:00:00:00:00:03', '', None),
        AccessPointInfo('00:00:00:00:00:04', 'unknown', -1),
    )


class ExportTests(unittest.TestCase):
    def test_txt_all_signals_numeric_sort_unicode_and_unknown_last(self):
        original = points()
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'signals.txt'
            self.assertEqual(export_signal_list(original, path), 4)
            with path.open(encoding='utf-8-sig', newline='') as stream:
                rows = list(csv.reader(stream, delimiter='\t'))
            self.assertEqual(rows[0], list(HEADERS))
            self.assertEqual([r[2] for r in rows[1:]], [original[i].bssid for i in (1, 0, 2, 3)])
            self.assertEqual(rows[1][1], original[1].ssid)
            self.assertEqual([r[0] for r in rows[1:]], ['1','2','3','4'])
            self.assertEqual(rows[1][4], '1')
            self.assertEqual(original, points())

    def test_xlsx_container_typed_values_and_literal_text(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'signals.xlsx'
            export_signal_list(points(), path)
            with ZipFile(path) as book:
                self.assertIsNone(book.testzip())
                for name in book.namelist():
                    ET.fromstring(book.read(name))
                sheet = ET.fromstring(book.read('xl/worksheets/sheet1.xml'))
                ns = {'s': 'http://schemas.openxmlformats.org/spreadsheetml/2006/main'}
                rows = sheet.findall('s:sheetData/s:row', ns)
                self.assertEqual(len(rows), 5)
                cells = {c.get('r'): c for c in rows[1]}
                self.assertEqual(cells['B2'].get('t'), 'inlineStr')
                self.assertEqual(cells['B2'].find('s:is/s:t',ns).text, points()[1].ssid)
                self.assertEqual(cells['D2'].find('s:v',ns).text, '-40')
                self.assertFalse(sheet.findall('.//s:f',ns))
                self.assertEqual(sheet.find('s:autoFilter',ns).get('ref'),'A1:I5')
                self.assertEqual(sheet.find('s:sheetViews/s:sheetView/s:pane',ns).get('state'),'frozen')

    def test_failure_and_cancel_preserve_old_output_and_remove_temporary(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'signals.xlsx'
            path.write_bytes(b'old')
            with patch('modules.capture_services.signal_list_export.os.replace', side_effect=PermissionError('locked')):
                with self.assertRaises(PermissionError):
                    export_signal_list(points(), path)
            self.assertEqual(path.read_bytes(), b'old')
            self.assertEqual(list(Path(tmp).iterdir()), [path])
            cancel = Event(); cancel.set()
            with self.assertRaises(InterruptedError):
                export_signal_list(points(), path, cancel)
            with self.assertRaises(TimeoutError):
                export_signal_list(points(), path, timeout=0)
            self.assertEqual(path.read_bytes(), b'old')

    def test_txt_tabs_newlines_and_invalid_xml_characters(self):
        entries = (replace(points()[0], ssid='a\tb\nc\x00<'),)
        with tempfile.TemporaryDirectory() as tmp:
            text = Path(tmp) / 'signals.txt'; book_path = Path(tmp)/'signals.xlsx'
            export_signal_list(entries,text)
            with text.open(encoding='utf-8-sig', newline='') as stream:
                self.assertEqual(list(csv.reader(stream,delimiter='\t'))[1][1],entries[0].ssid.replace('\x00', ' '))
            export_signal_list(entries,book_path)
            with ZipFile(book_path) as book:
                ET.fromstring(book.read('xl/worksheets/sheet1.xml'))

    def test_empty_and_unsupported_format_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            for entries, name in (((), 'empty.xlsx'),(points(),'wrong.csv')):
                with self.assertRaises(ValueError):export_signal_list(entries,Path(tmp)/name)
            self.assertEqual(list(Path(tmp).iterdir()),[])
