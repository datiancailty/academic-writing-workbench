"""No inference. Exercise the pinned adapter, auth boundary and public-event filter."""
from contextlib import ExitStack
import hashlib
import io
import stat
import tempfile
import json
import os
import pty
import select
import signal
import socket
import sys
import time
from http.client import HTTPConnection
from pathlib import Path
import subprocess
from threading import Event
import unittest
from unittest.mock import patch

from bridge import engines, contract, gates
from bridge.privacy import ROOT, is_sensitive
from bridge import __main__ as entry

INPUT = "仅供模拟的提示内容。"
OUTPUT = "样本读数为 12，编号[23]。"


def events(value=OUTPUT):
    message = {"type": "agent_message", "text": json.dumps({"revision": value})}
    return [json.dumps(item) for item in (
        {"type": "thread.started", "thread_id": "not-public"}, {"type": "turn.started"},
        {"type": "item.completed", "item": message}, {"type": "turn.completed"})]


class PrivateAllowlist(unittest.TestCase):
    """Inert files in an isolated home. No local program or account is used."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="paper-pin-", dir=engines.scratch_parent())
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name).resolve()
        root = self.home / "project"
        self.folder = root / ".local"
        self.folder.mkdir(mode=0o700, parents=True)
        self.pin = self.folder / "engine-allowlist.json"
        self.binary = self.home / "codex"
        self.binary.write_bytes(b"synthetic fixture only")
        self.binary.chmod(0o700)
        self.document = {"version": 1, "codex": {"path": str(self.binary),
                         "sha256": hashlib.sha256(self.binary.read_bytes()).hexdigest()}}
        self.pin.write_text(json.dumps(self.document))
        self.pin.chmod(0o600)
        stack = ExitStack()
        self.addCleanup(stack.close)
        stack.enter_context(patch.object(engines, "ROOT", root))
        stack.enter_context(patch.object(engines, "PIN_FILE", self.pin))
        stack.enter_context(patch.object(Path, "home", return_value=self.home))
        self.sign = stack.enter_context(patch.object(engines, "_official_signature", return_value=True))
        self.login = stack.enter_context(patch.object(engines, "membership", return_value=True))
        self.launch = stack.enter_context(patch.object(engines.process, "iter_lines", side_effect=lambda *_: (line for line in events())))
        self.adapter = engines.CodexCliAdapter()
        self.addCleanup(engines._fingerprint.cache_clear)

    def rejected(self):
        self.assertEqual(self.adapter.status(), {"available": False, "reason": "unverified_binary"})
        with self.assertRaises(engines.EngineError):
            list(self.adapter.run(INPUT, Event()))
        self.launch.assert_not_called()
        self.login.assert_not_called()

    def test_exact_entry_and_argv(self):
        self.assertTrue(self.adapter.status()["available"])
        self.assertEqual("".join(self.adapter.run(INPUT, Event())), OUTPUT)
        self.assertEqual(self.launch.call_args.args[0], (str(self.binary), *engines.CODEX_ARGS))
        self.sign.assert_called_once_with(self.binary)

    def test_missing_malformed_duplicate_extra_fields_and_untrusted_paths(self):
        self.pin.unlink()
        self.rejected()
        pin = self.document["codex"]
        payloads = [b"{}", b"{", b"\xff", b" " * 8193,
                    b'{"version":1,"version":1,"codex":' + json.dumps(pin).encode() + b"}"]
        forms = [{**self.document, "version": True}, {**self.document, "version": 2},
                 {**self.document, "launcher": "alternate"}, {"version": 1, "codex": []}]
        alternate = self.home / "alternate"
        alternate.write_bytes(self.binary.read_bytes())
        alternate.chmod(0o700)
        paths = ["codex", str(alternate), str(self.home / "project" / ".." / "codex"),
                 str(self.home) + os.sep * 2 + "codex", str(self.home / "project" / "codex"),
                 str(self.home.parent / "codex"), None]
        invalid = [{"path": name} for name in paths] + [{"args": ["extra"]}, {"sha256": "a" * 63},
                                                         {"sha256": 42}, {"sha256": "0" * 64}]
        forms.extend({"version": 1, "codex": {**pin, **bad}} for bad in invalid)
        for i, data in enumerate(payloads + [json.dumps(v).encode() for v in forms]):
            with self.subTest(case=i):
                self.pin.write_bytes(data)
                self.pin.chmod(0o600)
                self.rejected()
        self.sign.assert_not_called()

    def test_private_modes_and_owner_rechecked_after_success(self):
        self.assertEqual(engines.reviewed_binary(), self.binary)
        for item, mode in ((self.pin, 0o644), (self.pin, 0o400), (self.folder, 0o755),
                           (self.binary, 0o600), (self.binary, 0o722)):
            original = item.stat().st_mode & 0o777
            item.chmod(mode)
            self.rejected()
            item.chmod(original)
        real_stat = os.fstat
        for target in (self.pin, self.folder, self.binary):
            def foreign(fd):
                info = real_stat(fd)
                if info.st_ino != target.stat().st_ino:
                    return info
                fields = list(info)
                fields[stat.ST_UID] = os.getuid() + 123
                return os.stat_result(fields)
            with patch.object(engines.os, "fstat", side_effect=foreign):
                self.rejected()

    def test_file_links_and_parent_symlinks_refused(self):
        for item in (self.pin, self.binary):
            alias = item.with_suffix(".copy")
            os.link(item, alias)
            self.rejected()
            alias.unlink()
        for item in (self.pin, self.binary, self.folder):
            original = item.with_suffix(".kept")
            item.rename(original)
            item.symlink_to(original)
            self.rejected()
            item.unlink()
            original.rename(item)

    def test_changed_digest_binary_and_signer_fail_closed(self):
        self.assertEqual(engines.reviewed_binary(), self.binary)
        self.document["codex"]["sha256"] = "1" * 64
        self.pin.write_text(json.dumps(self.document))
        self.rejected()
        self.document["codex"]["sha256"] = hashlib.sha256(self.binary.read_bytes()).hexdigest()
        self.pin.write_text(json.dumps(self.document))
        self.binary.write_bytes(b"synthetic fixture else")
        self.rejected()
        self.document["codex"]["sha256"] = hashlib.sha256(self.binary.read_bytes()).hexdigest()
        self.pin.write_text(json.dumps(self.document))
        self.sign.return_value = False
        self.rejected()
        self.sign.side_effect = subprocess.TimeoutExpired("verifier", 1)
        self.rejected()

    def test_revocation_during_login_does_not_launch(self):
        def revoke():
            self.pin.chmod(0o644)
            return True

        self.login.side_effect = revoke
        with self.assertRaises(engines.EngineError):
            list(self.adapter.run(INPUT, Event()))
        self.launch.assert_not_called()


class Adapters(unittest.TestCase):
    def test_vetted_argv_stdin_environment_only(self):
        captured = []

        def stub(argv, prompt, env, cancel):
            captured.append((argv, prompt, env, cancel))
            yield from events()

        adapter = engines.CodexCliAdapter()
        vetted = ROOT / "synthetic-client"
        cancelled = Event()
        arbitrary = INPUT + "$(echo no); &&\n'分行'"
        with patch.dict(os.environ, {"OPENAI_" + "API" + "_KEY": "demo", "GEMINI_" + "API" + "_KEY": "demo",
                                     "CODEX_HOME": "untrusted", "HTTP_PROXY": "untrusted"}), \
             patch.object(engines, "membership", return_value=True), \
             patch.object(engines, "reviewed_binary", return_value=vetted), \
             patch.object(engines.process, "iter_lines", side_effect=stub):
            self.assertEqual("".join(adapter.run(arbitrary, cancelled)), OUTPUT)
        args, prompt, env, control = captured[0]
        self.assertEqual(args[:7], (str(vetted), "exec", "-", "--json", "--sandbox",
                                    "read-only", "--skip-git-repo-check"))
        self.assertTrue(Path(args[0]).is_absolute())
        self.assertIn("--ignore-user-config", args)
        self.assertIn("--ephemeral", args)
        self.assertNotIn(INPUT, str(args))
        self.assertEqual(arbitrary, prompt)
        self.assertEqual(set(env), {"PATH", "LANG", "HOME"})
        self.assertIs(control, cancelled)

    def test_signing_probe_is_fixed_and_isolated(self):
        seen = []
        binary = ROOT / "synthetic-client"

        def verify(argv, **options):
            directory = Path(options["cwd"])
            seen.append(directory)
            self.assertEqual(directory.stat().st_mode & 0o777, 0o500)
            self.assertEqual(list(directory.iterdir()), [])
            self.assertFalse(directory.is_relative_to(ROOT))
            self.assertEqual(argv[0], os.path.join(os.sep, "usr", "bin", "codesign"))
            self.assertEqual(argv[1:3], ("--verify", "--strict"))
            self.assertIn('identifier "codex"', argv[3])
            self.assertIn("anchor apple generic", argv[3])
            self.assertIn("certificate leaf", argv[3])
            self.assertEqual(argv[4:], (str(binary),))
            self.assertFalse(options.get("shell"))
            self.assertTrue(options["start_new_session"])
            self.assertEqual(options["env"], engines.clean_env())
            for key in ("stdin", "stdout", "stderr"):
                self.assertEqual(options[key], subprocess.DEVNULL)
            return subprocess.CompletedProcess(argv, 3)

        with patch.object(engines.process, "run_helper", side_effect=verify):
            self.assertFalse(engines._official_signature(binary))
        self.assertEqual(len(seen), 1)
        self.assertFalse(seen[0].exists())

    def test_status_must_be_an_exact_official_login(self):
        for rc, line, available in ((0, b"Logged in using ChatGPT\n", True),
                                    (1, b"Logged in using ChatGPT\n", False),
                                    (0, b"Logged in using API key\n", False),
                                    (0, b"ChatGPT: unknown\n", False)):
            with patch.object(Path, "home", return_value=ROOT / "synthetic-home"), \
                 patch.object(engines, "reviewed_binary", return_value=ROOT / "synthetic-client"), \
                 patch.object(engines.process, "run_helper",
                              return_value=subprocess.CompletedProcess((), rc, b"", line)) as client:
                self.assertEqual(engines.membership(), available)
                self.assertEqual(client.call_args.args[0][1:], ("login", "status"))
        for missing in (True, False):
            with patch.object(engines, "reviewed_binary", return_value=None if missing else ROOT / "synthetic-client"), \
                 patch.object(engines, "membership", return_value=False), \
                 patch.object(engines.process, "iter_lines") as launch:
                with self.assertRaises(engines.EngineError):
                    list(engines.CodexCliAdapter().run(INPUT, Event()))
                launch.assert_not_called()

    def test_cli_failure_ambiguous_events_and_reflections(self):
        good = events()
        for rows in ([], good[:-1], good[2:], good + [good[-1]], good + ["{}"],
                     good[:2] + ["{"] + good[2:], good[:2] + good[2:3] + good[2:],
                     good[:2] + ['{"type":"turn.failed"}'], events(INPUT), events(""),
                     events("wb2." + "a" * 43), events("password" + "=" + "x" * 15),
                     good[:2] + [json.dumps({"type": "item.completed", "item": {
                         "type": "agent_message", "text": json.dumps({"revision": "a", "other": "b"})}})] + good[3:]):
            with self.assertRaises(engines.EngineError):
                list(engines.CodexCliAdapter.parse(rows, INPUT))
        self.assertEqual("".join(engines.CodexCliAdapter.parse(events("汉🙂" * 400), INPUT)), "汉🙂" * 400)

    def test_gemini_headless_contract_stays_disabled(self):
        engine = engines.GeminiCliAdapter()
        self.assertFalse(engine.status()["available"])
        self.assertEqual(engine.args, ("-p", "", "--output-format", "stream-json"))
        with self.assertRaises(engines.EngineError):
            engine.run(INPUT, Event())
        data = json.dumps({"revision": OUTPUT})
        stream = [json.dumps({"type": "message", "role": "user", "content": INPUT})]
        stream += [json.dumps({"type": "message", "role": "assistant", "content": x}) for x in [data[:5], data[5:]]]
        stream += [json.dumps({"type": "result", "status": "success"})]
        self.assertEqual(list(engine.parse(stream, INPUT)), [OUTPUT])
        with self.assertRaises(engines.EngineError):
            list(engine.parse(stream[:-1], INPUT))

    def test_pairing_no_terminal_no_output(self):
        output, diagnostic = io.StringIO(), io.StringIO()
        with patch.object(entry, "terminal", side_effect=OSError), patch("sys.argv", ["bridge"]), \
             patch("sys.stdout", output), patch("sys.stderr", diagnostic), patch.object(entry, "Workbench") as app, \
             patch.object(entry.signal, "signal"), patch.object(entry.os, "umask"):
            self.assertEqual(entry.main(), 2)
            app.assert_not_called()
        self.assertFalse(output.getvalue() or "wb2." in diagnostic.getvalue())

    def test_foreground_entry_and_redirect_isolation(self):
        # Only a disposable controlling terminal sees pairing data. Both ordinary streams are redirected.
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
            probe.bind(("127.0.0.1", 0))
            port = probe.getsockname()[1]
        env = {k: os.environ[k] for k in ("HOME", "PATH", "LANG", "TMPDIR") if k in os.environ}
        cmd = [sys.executable, "-B", "-m", "bridge", "--port", str(port)]
        read_fd, write_fd = os.pipe()
        child, master = pty.fork()
        if not child:
            try:
                os.close(read_fd)
                os.dup2(write_fd, 1)
                os.dup2(write_fd, 2)
                os.close(write_fd)
                os.chdir(ROOT)
                os.execve(sys.executable, cmd, env)
            finally:
                os._exit(99)
        os.close(write_fd)
        try:
            received = bytearray()
            deadline = time.monotonic() + 8
            while b"Ctrl+C" not in received and time.monotonic() < deadline:
                if select.select([master], [], [], 0.1)[0]:
                    chunk = os.read(master, 8192)
                    if not chunk:
                        break
                    received.extend(chunk)
            self.assertTrue(received.count(b"wb2.") == 1)
            received.clear()
            conn = HTTPConnection("127.0.0.1", port, timeout=4)
            try:
                conn.request("GET", "/" + "api/health", headers={"Origin": "http://127.0.0.1:" + str(port)})
                response = conn.getresponse()
                self.assertEqual(response.status, 200)
                self.assertEqual(json.loads(response.read()), {"ok": True})
            finally:
                conn.close()
        finally:
            try:
                os.kill(child, signal.SIGTERM)
            except ProcessLookupError:
                pass
            until = time.monotonic() + 4
            while time.monotonic() < until:
                pid, status = os.waitpid(child, os.WNOHANG)
                if pid:
                    break
                time.sleep(0.04)
            else:
                os.kill(child, signal.SIGKILL)
                _, status = os.waitpid(child, 0)
            os.close(master)
            output = os.read(read_fd, 16384)
            os.close(read_fd)
            self.assertTrue(not output)
            self.assertEqual(os.waitstatus_to_exitcode(status), 0)

    def test_privacy_and_changes(self):
        for leak in ("配置api" + "_key" + "=" + "x" * 10, "用户名" + "：" + "示例",
                     "a" + chr(64) + "example.invalid", "wb2." + "a" * 43,
                     "user" + "name" + "：" + "sample", "账号" + "=" + "abc"):
            self.assertTrue(is_sensitive(leak))
        for a, b in (("不低于 4%", "低于 4%"), ("[23]", "[24]"), ("大于", "小于"),
                     ("读数可能为 4", "读数为 4"), ("🙂"+"甲"*5000+"12", "🙂"+"乙"*5000+"13")):
            ops = contract.diff(a, b)
            self.assertTrue(any(op["important"] for op in ops))
            self.assertEqual("".join(op["before"] for op in ops), a)
            self.assertEqual("".join(op["after"] for op in ops), b)

    def test_layer_failure_and_conflict_are_never_pass(self):
        data = ("6.3", "合成样本。", "合成样本。", {"section": "body"})
        for bad in ({}, {"status": "PASS", "findings": [{"severity": "block", "code": "conflict",
                                                         "message": "核定表冲突"}]},
                    {"status": "PASS", "findings": [{"severity": "unknown"}]}):
            with patch("bridge.gates.upstream_gate.check", return_value=bad):
                r = gates.check(*data)
                self.assertEqual(r["status"], "BLOCKED")
                self.assertEqual(r["upstream"]["status"], "BLOCKED")
        with patch("bridge.gates.personal_gate.check", side_effect=ValueError):
            self.assertEqual(gates.check(*data)["status"], "BLOCKED")
