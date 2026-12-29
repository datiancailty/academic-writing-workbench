"""Actual IPv4 HTTP tests with a disposable local history and a controlled JSONL client."""
from http.client import HTTPConnection
import json
import os
from pathlib import Path
import secrets
import stat
import sys
from tempfile import TemporaryDirectory
from threading import Thread
import time
import unittest

from bridge import contract, engines, process
from bridge.history import History, InvalidRecord, NAMES
from bridge.privacy import scratch_parent
from bridge.server import LocalHTTP, PREFIX, TOKEN_HEADER, trusted_origin, port_number
from bridge.service import Workbench

SOURCE = "前言🙂甲组耗时 12 秒，见[23]。结语"
REVISED = "甲组用时 12 秒，见[23]。"
BODY = SOURCE[3:-2]
TRUSTED = "https://writing.example.invalid"


def payload():
    return {"snapshot": {"task": "6.3", "source": SOURCE, "start": 3, "end": len(SOURCE) - 2,
                         "slot": "f0", "version": "4:" + contract.digest(SOURCE)},
            "engine": "codex", "prompt": "按约定修改以下合成正文。\n" + BODY,
            "settings": {"preset": "general", "lang": "zh", "mode": "native", "extra": False,
                         "variant": None, "switches": {name: False for name in contract.FEATURES}},
            "facts": {"section": "methods"}}


CLIENT = r"""
import json,os,sys,time
job=sys.argv[1]
prompt=sys.stdin.read()
assert not os.listdir('.') and (os.stat('.').st_mode & 0o777)==0o500
assert 'revision' in prompt
def emit(row):
 data=(json.dumps(row,ensure_ascii=False)+'\n').encode()
 for i in range(0,len(data),3):
  os.write(1,data[i:i+3])
emit({'type':'thread.started','thread_id':'internal-marker'})
emit({'type':'turn.started'})
emit({'type':'item.completed','item':{'type':'command_execution','command':'tool-marker'}})
emit({'type':'item.completed','item':{'type':'reasoning','text':'reasoning-marker'}})
emit({'type':'item.completed','item':{'type':'agent_message','text':'ignore-marker','phase':'commentary'}})
print('stderr-marker',file=sys.stderr)
if job=='error':
 emit({'type':'error','message':prompt})
 sys.exit(1)
text='甲组用时 12 秒，见[23]。'
if job=='blocked': text=text.replace('12','13')
if job=='sensitive': text='pass'+'word'+'='+'z'*20
if job=='echo': text=prompt
emit({'type':'item.completed','item':{'type':'agent_message','text':json.dumps({'revision':text},ensure_ascii=False)}})
if job=='wait':time.sleep(60)
if job!='incomplete':emit({'type':'turn.completed','usage':{'input_tokens':10}})
"""


class Controlled(engines.CodexCliAdapter):
    behavior = "ok"
    calls = 0

    def status(self):
        return {"available": True, "reason": "membership"}

    def run(self, prompt, cancel):
        self.calls += 1
        lines = process.iter_lines((sys.executable, "-B", "-c", CLIENT, self.behavior),
                                   prompt, engines.clean_env(), cancel, timeout=8, grace=0.1)
        try:
            yield from self.parse(lines, prompt)
        except process.ProcessFailure as exc:
            raise engines.EngineError(exc.code) from None
        finally:
            lines.close()


class HTTPFlow(unittest.TestCase):
    def setUp(self):
        self.tmp = TemporaryDirectory(dir=scratch_parent(), prefix="paper-http-")
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name).resolve()
        self.shown, self.engine = [], Controlled()
        self.app = Workbench(self.shown.append, history=History(self.root),
                             adapters={"codex": self.engine, "gemini": engines.GeminiCliAdapter()})
        self.server = LocalHTTP(0, self.app, [TRUSTED])
        self.port = self.server.server_port
        self.origin = "http://127.0.0.1:" + str(self.port)
        self.headers = {"Origin": self.origin, TOKEN_HEADER: self.shown[-1]}
        self.thread = Thread(target=self.server.serve_forever, args=(0.03,))
        self.thread.start()
        self.addCleanup(self.close)

    def close(self):
        self.server.shutdown()
        self.app.close()
        self.server.server_close()
        self.thread.join(3)
        self.assertFalse(self.thread.is_alive())

    def send(self, method, endpoint, data=None, headers=None, *, raw=False, duplicate=None, live=False):
        conn = HTTPConnection("127.0.0.1", self.port, timeout=10)
        path = endpoint if raw else PREFIX + endpoint
        extra = dict(self.headers if headers is None else headers)
        body = b""
        if data is not None:
            body = data if isinstance(data, bytes) else json.dumps(data, ensure_ascii=False).encode()
            extra.setdefault("Content-Type", "application/json")
            extra.setdefault("Content-Length", str(len(body)))
        conn.putrequest(method, path, skip_host="Host" in extra)
        for k, v in extra.items():
            conn.putheader(k, v)
        if duplicate:
            conn.putheader(*duplicate)
        conn.endheaders(body)
        r = conn.getresponse()
        if live:
            return conn, r
        try:
            return r.status, dict(r.getheaders()), r.read()
        finally:
            conn.close()

    def result(self, method, endpoint, status=200, **kwargs):
        actual, _, raw = self.send(method, endpoint, **kwargs)
        self.assertEqual(actual, status)
        return json.loads(raw) if raw else None

    def execute(self, body=None):
        status, headers, raw = self.send("POST", "run", body or payload())
        self.assertEqual(status, 200)
        self.assertTrue(headers["Content-Type"].startswith("text/event-stream"))
        frames = [json.loads(line[6:]) for line in raw.splitlines() if line.startswith(b"data: ")]
        self.assertEqual(raw.count(b"event: terminal"), 1)
        self.assertEqual(len({data["run_id"] for data in frames}), 1)
        self.assertEqual(frames[0]["state"], "running")
        for word in ("internal-marker", "tool-marker", "reasoning-marker", "ignore-marker",
                     "stderr-marker", "input_tokens", "按约定修改", self.shown[-1]):
            self.assertFalse(word.encode() in raw)
        return frames, self.result("POST", "runs/" + frames[0]["run_id"])

    def test_navigation_health_and_get_origin(self):
        self.assertEqual(self.server.server_address[0], "127.0.0.1")
        for path in ("/", "/index.html?task=6.3&lang=zh", "/LICENSE"):
            status, _, body = self.send("GET", path, headers={}, raw=True)
            self.assertEqual(status, 200)
            self.assertTrue(b"MIT License" in body)
        for path in ("/web/", "/../", "/" + "bridge/server.py", "/" + "runs/",
                     "/.local/", "/%2e%2e/", "/?unlisted=1", "//api/health"):
            self.assertGreaterEqual(self.send("GET", path, headers={}, raw=True)[0], 400)
        for method in ("GET", "POST"):
            self.assertEqual(self.result(method, "health", headers={"Origin": self.origin}), {"ok": True})
            self.result(method, "health", 403, headers={})
            self.result(method, "engines/status", 401, headers={"Origin": self.origin})
            self.assertFalse(self.result(method, "engines/status")["gemini"]["available"])
            self.assertEqual(self.result(method, "runs"), {"runs": []})
        self.assertFalse((self.root / "runs").exists())

    def test_precise_origin_and_session_binding(self):
        for invalid in ("null", "*", "http://localhost:1", "https://127.0.0.1:" + str(self.port),
                        TRUSTED + ".other.invalid", TRUSTED + "/", TRUSTED + ":89", TRUSTED + ", " + self.origin):
            self.result("GET", "health", 403, headers={"Origin": invalid})
        for host in ("localhost", "localhost:2", "127.0.0.1:99999", "other.invalid:" + str(self.port)):
            self.result("GET", "health", 403, headers={**self.headers, "Host": host})
        for key, value in (("Origin", self.origin), ("Host", "localhost"), (TOKEN_HEADER, self.shown[0])):
            self.result("GET", "runs", 403, duplicate=(key, value))
        self.result("GET", "runs", headers={**self.headers, "Origin": TRUSTED})
        self.result("GET", "runs", 401)
        self.assertEqual(self.result("POST", "disconnect", headers={**self.headers, "Origin": TRUSTED}),
                         {"disconnected": True})
        self.assertEqual(len(self.shown), 2)
        self.assertTrue(self.shown[0] != self.shown[1])
        self.result("GET", "runs", 401)
        self.headers[TOKEN_HEADER] = self.shown[1]
        self.result("GET", "runs")
        self.app.pairing.expires = time.monotonic() - 1
        self.result("GET", "runs", 401)

    def test_preflight_has_no_side_effect_or_authority(self):
        hs = {"Origin": TRUSTED, "Access-Control-Request-Method": "POST",
              "Access-Control-Request-Headers": "Content-Type, X-Bridge-Token",
              "Access-Control-Request-Private-Network": "true"}
        status, headers, body = self.send("OPTIONS", "run", headers=hs)
        self.assertEqual((status, body), (204, b""))
        self.assertEqual(headers["Access-Control-Allow-Origin"], TRUSTED)
        self.assertEqual(headers["Access-Control-Allow-Private-Network"], "true")
        self.assertEqual(headers["Vary"], "Origin")
        self.assertIsNone(self.app.pairing.origin)
        self.result("POST", "run", 401, headers={"Origin": TRUSTED}, data=payload())
        self.result("OPTIONS", "run", 405, headers={**hs, "Access-Control-Request-Method": "DELETE"})
        self.result("OPTIONS", "run", 403, headers={**hs, "Access-Control-Request-Headers": "not-allowed"})
        self.result("OPTIONS", "run", 403, headers={**hs, "Origin": "null"})
        self.assertFalse(self.engine.calls or (self.root / "runs").exists())

    def test_bad_paths_methods_bodies_missing_auth(self):
        for path in ("runs?x=1", "run/../stop", "runs/%2e%2e", "runs/../", "health/", "run//stop"):
            self.result("GET", path, 404)
        self.result("GET", "run", 405)
        self.result("POST", "run", 415, data=b"{}", headers={**self.headers, "Content-Type": "text/plain"})
        self.result("POST", "run", 422, data=b'{"a":1,"a":2}')
        self.result("POST", "run", 422, data=b'{"a":NaN}')
        self.result("POST", "run", 413, headers={**self.headers, "Content-Length": "2000000"})
        self.result("POST", "run", 403, headers={**self.headers, "Transfer-Encoding": "chunked"})
        for method, name in (("POST", "run"), ("POST", "gate/check"), ("POST", "run/" + "a" * 32 + "/stop"),
                             ("GET", "engines/status"), ("GET", "runs"), ("GET", "runs/" + "a" * 32),
                             ("DELETE", "runs/" + "a" * 32)):
            self.result(method, name, 401, headers={"Origin": self.origin, TOKEN_HEADER: "invalid"})
        for k, value in (("command", "bad"), ("args", []), ("engine", "random"), ("facts", {})):
            self.result("POST", "run", 422, data={**payload(), k: value})
        for k, value in (("start", -1), ("end", 5000), ("slot", "../"), ("slot", "f99"), ("task", "6.99"), ("version", "stale")):
            data = payload()
            data["snapshot"][k] = value
            self.result("POST", "run", 422, data=data)
        self.assertEqual(self.engine.calls, 0)

    def test_successful_full_archive_and_history(self):
        frames, record = self.execute()
        self.assertEqual(frames[-1]["state"], "completed")
        self.assertEqual("".join(item.get("text", "") for item in frames), REVISED)
        name = record["meta"]["run_id"]
        folder = self.root / "runs" / name
        self.assertEqual(set(os.listdir(folder)), set(NAMES.values()))
        for path in (folder, folder.parent):
            self.assertEqual(stat.S_IMODE(path.lstat().st_mode), 0o700)
        for f in folder.iterdir():
            self.assertEqual(stat.S_IMODE(f.lstat().st_mode), 0o600)
            self.assertEqual(f.stat().st_uid, os.getuid())
            self.assertFalse(self.shown[-1].encode() in f.read_bytes())
        self.assertEqual(record["snapshot"]["source"], SOURCE)
        self.assertEqual(record["snapshot"]["scope_sha256"], contract.digest(BODY))
        self.assertEqual(record["prompt"], engines.online_prompt(payload()["prompt"], BODY))
        self.assertEqual(record["meta"]["baseline_sha"], contract.BASELINE)
        self.assertTrue(record["meta"]["overlay"].startswith("overlay-"))
        self.assertEqual(record["meta"]["settings"], payload()["settings"])
        self.assertGreater(record["meta"]["elapsed_ms"], 0)
        self.assertFalse(record["candidate"]["draft"])
        changes = record["candidate"]["diff"]
        self.assertEqual("".join(d["before"] for d in changes), BODY)
        self.assertEqual("".join(d["after"] for d in changes), REVISED)
        for key in ("personal", "upstream"):
            self.assertIn(record["gates"][key]["status"], ("PASS", "WARN"))
        self.assertEqual(self.result("GET", "runs/" + name), record)
        summary = self.result("GET", "runs")["runs"][0]
        self.assertNotIn("prompt", summary)
        self.assertEqual(summary["state"], "completed")
        self.result("DELETE", "runs/" + name)
        self.assertFalse(folder.exists())
        self.result("GET", "runs/" + name, 404)
        self.assertEqual(self.result("POST", "runs"), {"runs": []})

    def test_sanitized_failed_interrupted_and_blocked_runs(self):
        for behavior in ("error", "echo", "sensitive", "incomplete", "blocked"):
            with self.subTest(behavior=behavior):
                self.engine.behavior = behavior
                frames, record = self.execute()
                state = "blocked" if behavior == "blocked" else "failed"
                self.assertEqual(frames[-1]["state"], state)
                self.assertEqual(record["meta"]["state"], state)
                self.assertTrue(record["candidate"]["draft"])
                self.assertEqual(record["gates"]["status"], "BLOCKED")
                if behavior == "incomplete":
                    self.assertEqual(record["candidate"]["text"], REVISED)
                if behavior == "blocked":
                    self.assertTrue(any(d["important"] for d in record["candidate"]["diff"]))
                if behavior in ("sensitive", "echo"):
                    self.assertFalse(any("text" in item for item in frames))
                    self.assertEqual(record["candidate"]["text"], "")
        self.assertEqual(len(self.app.history.list()), 5)

    def test_redacted_rejection_and_unavailable_engine(self):
        for marker in (self.shown[-1], "user" + "name" + "=" + "test-example",
                       "a" + chr(64) + "example.invalid", "api" + "_key" + "=" + secrets.token_hex(10)):
            request = payload()
            request["prompt"] += "\n" + marker
            frames, record = self.execute(request)
            self.assertEqual(frames[-1]["code"], "unsafe_input")
            self.assertTrue(record["snapshot"]["redacted"])
            self.assertFalse(marker in json.dumps(record))
            self.assertEqual(record["prompt"], "")
        frames, record = self.execute({**payload(), "engine": "gemini"})
        self.assertEqual(frames[-1]["code"], "unavailable")
        self.assertEqual(record["meta"]["state"], "failed")
        self.assertEqual(self.engine.calls, 0)

    def test_stop_ownership_and_draft(self):
        self.engine.behavior = "wait"
        conn, response = self.send("POST", "run", payload(), live=True)
        try:
            self.assertEqual(response.status, 200)
            response.readline()
            name = json.loads(response.readline()[6:])["run_id"]
            self.assertTrue(any(response.readline().strip() == b"event: delta" for _ in range(6)))
            self.assertFalse(self.app.stop("unrelated", name))
            self.result("POST", "run/" + "c" * 32 + "/stop", 404)
            self.result("DELETE", "runs/" + name, 409)
            self.result("POST", "run", 409, data=payload())
            self.result("POST", "run/" + name + "/stop", 202)
            ending = response.read()
            self.assertEqual(ending.count(b"event: terminal"), 1)
            self.assertIn(b'"state":"stopped"', ending)
        finally:
            conn.close()
        record = self.result("GET", "runs/" + name)
        self.assertTrue(record["candidate"]["draft"])
        self.assertEqual(record["candidate"]["text"], REVISED)
        self.assertEqual(record["meta"]["state"], "stopped")
        self.result("POST", "run/" + name + "/stop", 404)

    def test_stream_disconnect_reaps_and_records(self):
        self.engine.behavior = "wait"
        conn, response = self.send("POST", "run", payload(), live=True)
        try:
            response.readline()
            name = json.loads(response.readline()[6:])["run_id"]
            self.assertTrue(any(response.readline().strip() == b"event: delta" for _ in range(6)))
            self.assertTrue((self.root / "runs" / name).is_dir())
        finally:
            response.close()
            conn.close()
        until = time.monotonic() + 5
        while self.app.jobs and time.monotonic() < until:
            time.sleep(0.04)
        self.assertFalse(self.app.jobs)
        result = self.app.history.get(name)
        self.assertEqual(result["meta"]["state"], "failed")
        self.assertEqual(result["meta"]["code"], "disconnected")
        self.assertTrue(result["candidate"]["draft"])
        self.assertEqual(self.engine.calls, 1)

    def test_gate_endpoint_and_upstream_block_cannot_be_waived(self):
        request = {"task": "6.3", "source": BODY, "candidate": REVISED,
                   "facts": {"section": "methods", "doctor": True, "numbers": True}}
        result = self.result("POST", "gate/check", data=request)
        self.assertEqual(len(result["upstream"]["reports"]), 3)
        self.assertEqual(result["personal"]["metrics"]["ai_status"], "UNTESTED")
        missing = {**request, "task": "3.1", "facts": {}}
        self.result("POST", "gate/check", 422, data=missing)
        blocked = {"task": "9.2", "source": "我们已补充了实验", "candidate": "我们已补充了实验",
                   "facts": {"no_new_experiments": True, "partial_scope": False, "unconfirmed_declarations": True}}
        result = self.result("POST", "gate/check", data=blocked)
        self.assertEqual(result["status"], "BLOCKED")
        self.assertEqual(result["upstream"]["status"], "BLOCKED")
        self.assertNotEqual(result["personal"]["status"], "BLOCKED")
        self.assertFalse((self.root / "runs").exists())

    def test_directory_symlink_file_hardlink_and_tamper_are_rejected(self):
        frames, _ = self.execute()
        name = frames[-1]["run_id"]
        store = self.app.history
        folder = self.root / "runs" / name
        other = self.root / "safe-sentinel"
        other.write_text("unrelated")
        leaf = folder / "prompt.txt"
        original = leaf.read_bytes()
        leaf.unlink()
        leaf.symlink_to(other)
        for func in (store.get, store.delete):
            with self.assertRaises((InvalidRecord, OSError)):
                func(name)
        leaf.unlink()
        os.link(other, leaf)
        with self.assertRaises(InvalidRecord):
            store.delete(name)
        self.assertEqual(other.read_text(), "unrelated")
        leaf.unlink()
        leaf.touch(mode=0o600)
        leaf.write_bytes(original + b"x")
        with self.assertRaises(InvalidRecord):
            store.get(name)
        leaf.write_bytes(original)
        extra = folder / "unknown"
        extra.touch()
        with self.assertRaises(InvalidRecord):
            store.delete(name)
        extra.unlink()
        folder.chmod(0o755)
        with self.assertRaises(InvalidRecord):
            store.get(name)
        folder.chmod(0o700)
        store.delete(name)
        (self.root / "runs").rmdir()
        (self.root / "runs").symlink_to(self.root)
        with self.assertRaises(OSError):
            store.get(name)
        self.assertEqual(other.read_text(), "unrelated")


class TrustSyntax(unittest.TestCase):
    def test_trust_is_canonical_and_ports_are_decimal(self):
        for valid in (TRUSTED, "http://localhost:4555", "https://example.invalid:9443"):
            self.assertEqual(trusted_origin(valid), valid)
        for bad in ("", "*", "null", "file:", "https://*.example.invalid", "http://example.invalid",
                    TRUSTED + "/", TRUSTED + ":0", TRUSTED + ":443", TRUSTED + "?q", TRUSTED + "#",
                    "https://x" + chr(64) + "example.invalid", "https://example.invalid:65536", "https://.invalid"):
            with self.assertRaises(ValueError):
                trusted_origin(bad)
        for bad in (0, -1, 65536, "0088", "9.9", "8/"):
            with self.assertRaises(ValueError):
                port_number(bad)
