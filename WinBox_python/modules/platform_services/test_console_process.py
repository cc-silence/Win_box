"""只运行本次合成子进程，核实 Windows 终端输入与有界资源释放。"""

import os
import sys
import tempfile
import unittest
from pathlib import Path
from threading import Event, Thread
from unittest.mock import patch

from .console_process import ConsoleProcess


@unittest.skipUnless(os.name == "nt", "Windows ConPTY")
class ConsoleProcessTests(unittest.TestCase):
    """真实伪控制台烟测不启动 Hashcat、不接触 GPU 或用户数据。"""

    def test_console_key_without_newline_and_output_cleanup(self):
        ready = Event()
        output = bytearray()
        errors = []
        with tempfile.TemporaryDirectory() as directory:
            process = ConsoleProcess([sys.executable, "-u", "-c",
                "import msvcrt; print('READY', flush=True); key=msvcrt.getwch(); print('KEY='+key, flush=True)"], directory)

            def read():
                try:
                    while True:
                        chunk = process.stdout.read1(4096)
                        if not chunk:
                            break
                        output.extend(chunk)
                        if b"READY" in output:
                            ready.set()
                except OSError as exc:
                    errors.append(exc)

            reader = Thread(target=read, name="WinBoxConsoleTestRead", daemon=True)
            reader.start()
            try:
                self.assertTrue(ready.wait(5), repr(output))
                process.stdin.write(b"q")
                self.assertEqual(process.wait(timeout=5), 0)
            finally:
                if process.poll() is None:
                    process.kill()
                    process.wait(timeout=5)
                process.close_console()
                reader.join(timeout=5)
                self.assertFalse(reader.is_alive())
                process.close()
            self.assertFalse(errors)
            self.assertIn(b"KEY=q", output)
            self.assertTrue(process.stdin.closed)
            self.assertTrue(process.stdout.closed)

    def test_runner_uses_console_key_and_engine_checkpoint_with_vt_output(self):
        from modules.crack_services.hashcat_runner import HashcatPlan, HashcatRunner
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            target, dictionary = root / "input.22000", root / "dict.txt"
            target.write_bytes(b"synthetic input")
            dictionary.write_bytes(b"synthetic dictionary")
            plan = HashcatPlan(exe=sys.executable, hash_file=str(target), dictionaries=(str(dictionary),),
                               session_dir=root, potfile=root / "potfile")
            progress = []
            runner = HashcatRunner(plan)
            def report(payload):
                progress.append(payload)
                if payload.get("current") == 9:
                    runner.request_stop()
            runner._progress = report
            script = (
                "import msvcrt,sys; from pathlib import Path; "
                "print('Status...........: Running', flush=True); "
                "print('Progress.........: 9/100', flush=True); "
                "key=msvcrt.getwch(); assert key=='q', repr(key); "
                "Path(sys.argv[1]).write_bytes(b'engine-safe-word=4'); sys.exit(2)"
            )
            def spawn(args, cwd):
                restore = args[args.index("--restore-file-path") + 1]
                return ConsoleProcess([sys.executable, "-u", "-c", script, str(restore)], cwd)
            with patch("modules.crack_services.hashcat_runner.ConsoleProcess", side_effect=spawn), \
                    patch.object(runner, "STARTUP_TIMEOUT", 2), patch.object(runner, "EXIT_TIMEOUT", 2):
                result = runner.run()
            self.assertTrue(result.get("cancelled"), result)
            self.assertFalse(result.get("error"), result)
            self.assertTrue(any(p.get("current") == 9 for p in progress), progress)
            self.assertEqual(next(root.glob("*.restore")).read_bytes(), b"engine-safe-word=4")
            self.assertFalse(list(root.glob("*.exhausted")))
            self.assertIsNone(runner._process)
            self.assertIsNone(runner._pump)

    def test_failed_launch_releases_console(self):
        with tempfile.TemporaryDirectory() as directory:
            with self.assertRaises(OSError):
                ConsoleProcess([str(Path(directory) / "missing.exe")], directory)
