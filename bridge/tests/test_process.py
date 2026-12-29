import os
import stat
import subprocess
import sys
import threading
import time
import unittest
from unittest import mock

import bridge.process as process_module
from bridge.process import ProcessFailure, iter_lines, terminate_all


PYTHON = sys.executable


def command(source: str, *args: str) -> tuple[str, ...]:
    return (PYTHON, "-u", "-c", source, *args)


def gone(pid: int, wait: float = 1.0) -> bool:
    deadline = time.monotonic() + wait
    while time.monotonic() < deadline:
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return True
        except PermissionError:
            return False
        time.sleep(0.01)
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return True
    return False


class ProcessTests(unittest.TestCase):
    def test_short_helpers_stop_as_a_group(self):
        captured = []
        errors = []
        real = subprocess.Popen
        ready = threading.Event()
        child = "import signal,time;signal.signal(signal.SIGTERM,signal.SIG_IGN);time.sleep(30)"
        source = ("import subprocess,sys,signal,time\n"
                  "signal.signal(signal.SIGTERM,signal.SIG_IGN)\n"
                  f"p=subprocess.Popen([sys.executable,'-c',{child!r}])\n"
                  "print(p.pid,flush=True)\ntime.sleep(30)")

        def spawn(*args, **options):
            proc = real(*args, **options)
            captured.append((proc, int(proc.stdout.readline())))
            ready.set()
            return proc

        def run():
            try:
                process_module.run_helper(command(source), cwd=os.getcwd(), env={}, timeout=5,
                                          stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                          stderr=subprocess.PIPE, start_new_session=True, close_fds=True)
            except subprocess.SubprocessError as exc:
                errors.append(str(exc))

        with mock.patch.object(process_module.subprocess, "Popen", side_effect=spawn):
            worker = threading.Thread(target=run)
            worker.start()
            self.assertTrue(ready.wait(3))
            terminate_all()
            worker.join(3)
        self.assertFalse(worker.is_alive())
        self.assertEqual(errors, ["stopped"])
        proc, descendant = captured[0]
        self.assertTrue(gone(proc.pid) and gone(descendant))
        self.assertTrue(proc.stdout.closed and proc.stderr.closed)

    def test_helper_timeout_and_shutdown_barrier(self):
        options = dict(cwd=os.getcwd(), env={}, timeout=0.1, stdin=subprocess.DEVNULL,
                       stdout=subprocess.PIPE, stderr=subprocess.PIPE, start_new_session=True, close_fds=True)
        with self.assertRaises(subprocess.TimeoutExpired):
            process_module.run_helper(command("import time;time.sleep(30)"), **options)
        with mock.patch.object(process_module, "shutdown_requested", threading.Event()) as closing:
            closing.set()
            with mock.patch.object(process_module.subprocess, "Popen") as spawn:
                with self.assertRaises(subprocess.SubprocessError):
                    process_module.run_helper(command("print('never')"), **options)
                with self.assertRaises(ProcessFailure):
                    list(iter_lines(command("print('never')"), "", {}, threading.Event()))
                spawn.assert_not_called()
        self.assertFalse(process_module._ACTIVE)

    def test_cross_chunk_input_stderr_and_final_line(self):
        source = (
            "import sys,time\n"
            "data=sys.stdin.buffer.read()\n"
            "sys.stderr.write('e'*200000)\n"
            "sys.stdout.buffer.write(data[:2]);sys.stdout.flush()\n"
            "time.sleep(.02)\n"
            "sys.stdout.buffer.write(data[2:]+b'\\nlast');sys.stdout.flush()\n"
        )
        lines = list(
            iter_lines(
                command(source),
                "alpha",
                {"PYTHONUNBUFFERED": "1"},
                threading.Event(),
                timeout=2,
                grace=0.05,
            )
        )
        self.assertEqual(lines, ["alpha", "last"])

    def test_argument_environment_and_read_only_empty_cwd(self):
        source = (
            "import os,stat,sys\n"
            "print(os.getcwd())\n"
            "print(sys.argv[1])\n"
            "print(os.environ.get('PROC_MARK',''))\n"
            "print(oct(stat.S_IMODE(os.stat('.').st_mode)))\n"
            "print(len(os.listdir('.')))\n"
            "print(sys.stdin.read())\n"
        )
        lines = list(
            iter_lines(
                command(source, "fixed-arg"),
                "body",
                {"PROC_MARK": "present"},
                threading.Event(),
                timeout=2,
                grace=0.05,
            )
        )
        self.assertEqual(lines[1:], ["fixed-arg", "present", "0o500", "0", "body"])
        self.assertFalse(os.path.exists(lines[0]))

    def test_nonzero_exit_does_not_expose_stderr(self):
        source = "import sys; print('before'); sys.stderr.write('hidden text'); raise SystemExit(7)"
        with self.assertRaises(ProcessFailure) as raised:
            list(iter_lines(command(source), "", {}, threading.Event(), timeout=2, grace=0.05))
        self.assertEqual(raised.exception.code, "engine_failed")
        self.assertEqual(str(raised.exception), "engine_failed")
        self.assertNotIn("hidden", str(raised.exception))

    def test_invalid_utf8(self):
        source = "import sys;sys.stdout.buffer.write(bytes((255,10)))"
        with self.assertRaises(ProcessFailure) as raised:
            list(iter_lines(command(source), "", {}, threading.Event(), timeout=2, grace=0.05))
        self.assertEqual(raised.exception.code, "invalid_output")

    def test_output_limits(self):
        source = "import sys;sys.stdout.buffer.write(b'x'*100)"
        with mock.patch.object(process_module, "MAX_OUTPUT_BYTES", 32):
            with self.assertRaises(ProcessFailure) as raised:
                list(iter_lines(command(source), "", {}, threading.Event(), timeout=2, grace=0.05))
        self.assertEqual(raised.exception.code, "output_limit")

        with mock.patch.object(process_module, "MAX_OUTPUT_BYTES", 1024):
            with mock.patch.object(process_module, "MAX_LINE_BYTES", 8):
                with self.assertRaises(ProcessFailure) as raised:
                    list(
                        iter_lines(
                            command("import sys;sys.stdout.write('x'*9)"),
                            "",
                            {},
                            threading.Event(),
                            timeout=2,
                            grace=0.05,
                        )
                    )
        self.assertEqual(raised.exception.code, "output_limit")

    def test_pre_cancel_and_shell_like_argument(self):
        cancel = threading.Event()
        cancel.set()
        with self.assertRaises(ProcessFailure) as raised:
            list(iter_lines(command("print('never')"), "", {}, cancel))
        self.assertEqual(raised.exception.code, "stopped")

        bad_argv = (PYTHON + ";not-a-second-command", "-c", "print('never')")
        with self.assertRaises(ProcessFailure) as raised:
            list(iter_lines(bad_argv, "", {}, threading.Event(), timeout=2, grace=0.05))
        self.assertEqual(raised.exception.code, "spawn_failed")

    def test_timeout_escalates_when_term_is_ignored(self):
        source = (
            "import os,signal,time;"
            "signal.signal(signal.SIGTERM,signal.SIG_IGN);"
            "print(os.getpid(),flush=True);time.sleep(30)"
        )
        stream = iter_lines(command(source), "", {}, threading.Event(), timeout=0.08, grace=0.03)
        pid = int(next(stream))
        started = time.monotonic()
        with self.assertRaises(ProcessFailure) as raised:
            next(stream)
        elapsed = time.monotonic() - started
        self.assertEqual(raised.exception.code, "timeout")
        self.assertLess(elapsed, 1.0)
        self.assertTrue(gone(pid))

    def test_generator_close_terminates_group(self):
        source = "import os,time;print(os.getpid(),flush=True);time.sleep(30)"
        stream = iter_lines(command(source), "", {}, threading.Event(), timeout=10, grace=0.03)
        pid = int(next(stream))
        stream.close()
        self.assertTrue(gone(pid))

    def test_cancel_during_large_input(self):
        source = "import sys,time\nwhile sys.stdin.buffer.read(1): time.sleep(.0001)\n"
        cancel = threading.Event()
        result: list[str] = []

        def run() -> None:
            try:
                result.extend(
                    iter_lines(
                        command(source),
                        "x" * (2 * 1024 * 1024),
                        {},
                        cancel,
                        timeout=10,
                        grace=0.03,
                    )
                )
            except ProcessFailure as failure:
                result.append(failure.code)

        worker = threading.Thread(target=run)
        worker.start()
        time.sleep(0.08)
        cancel.set()
        worker.join(2)
        self.assertFalse(worker.is_alive())
        self.assertEqual(result, ["stopped"])

    def test_terminate_all_and_parent_exit_descendant_cleanup(self):
        source = "import time;time.sleep(30)"
        result: list[str] = []

        def run() -> None:
            try:
                result.extend(
                    iter_lines(
                        command(source),
                        "",
                        {},
                        threading.Event(),
                        timeout=10,
                        grace=0.03,
                    )
                )
            except ProcessFailure as failure:
                result.append(failure.code)

        worker = threading.Thread(target=run)
        worker.start()
        time.sleep(0.08)
        terminate_all()
        worker.join(2)
        self.assertFalse(worker.is_alive())
        self.assertEqual(result, ["stopped"])

        child = "import signal,time;signal.signal(signal.SIGTERM,signal.SIG_IGN);time.sleep(30)"
        parent = f"import subprocess,sys; p=subprocess.Popen([sys.executable,'-c',{child!r}]); print(p.pid,flush=True)"
        stream = iter_lines(command(parent), "", {}, threading.Event(), timeout=2, grace=0.03)
        pid = int(next(stream))
        with self.assertRaises(ProcessFailure) as raised:
            next(stream)
        self.assertEqual(raised.exception.code, "engine_failed")
        self.assertTrue(gone(pid))


if __name__ == "__main__":
    unittest.main()
