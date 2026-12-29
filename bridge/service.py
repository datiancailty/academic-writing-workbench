"""Coordinate paired jobs, cancellation, durable records, and strictly typed public events."""
from dataclasses import dataclass, field
from datetime import datetime, timezone
import hmac
import queue
import secrets
import threading
import time

from . import contract, gates, engines, process
from .history import History
from .privacy import is_sensitive

SAFE_ERRORS = {"unsafe_output", "unavailable", "engine_failed", "timeout", "spawn_failed", "stopped",
               "invalid_output", "output_limit", "missing_terminal", "no_revision", "unsafe_input",
               "disconnected", "storage_failed", "gate_blocked", "conflict", "expired"}


class Pairing:
    def __init__(self, display, ttl=1800):
        self.display = display
        self.ttl = ttl
        self.lock = threading.Lock()
        self.rotate()

    def rotate(self):
        with self.lock:
            self.origin = None
            self.session = secrets.token_hex(16)
            self.key = "wb2." + secrets.token_urlsafe(32)
            self.expires = time.monotonic() + self.ttl
            self.display(self.key)

    def authorize(self, origin, provided):
        with self.lock:
            if (time.monotonic() >= self.expires or not isinstance(provided, str) or not provided.isascii()
                    or not hmac.compare_digest(self.key, provided) or self.origin not in (None, origin)):
                return None
            self.origin = origin
            return self.session

    def active(self, session):
        with self.lock:
            return session == self.session and time.monotonic() < self.expires

    def clear(self):
        with self.lock:
            self.key = self.origin = self.session = None
            self.expires = 0


@dataclass
class Job:
    session: str
    data: dict
    name: str = field(default_factory=lambda: secrets.token_hex(16))
    cancel: threading.Event = field(default_factory=threading.Event)
    events: queue.Queue = field(default_factory=queue.Queue)
    reason: str = "stopped"
    thread: threading.Thread = None
    terminal: bool = False

    def emit(self, kind, **fields):
        self.events.put((kind, {"run_id": self.name, **fields}))


class Busy(Exception):
    pass


class Workbench:
    def __init__(self, display, *, history=None, adapters=None, ttl=1800):
        self.history = history or History()
        self.engines = engines.adapters() if adapters is None else adapters
        self.jobs = {}
        self.lock = threading.RLock()
        self.closed = False
        self.base, self.overlay = contract.baseline()
        self.pairing = Pairing(display, ttl)

    def rotate(self, session):
        with self.lock:
            if self.closed or session != self.pairing.session:
                return
            for job in self.jobs.values():
                if job.session == session and not job.terminal:
                    job.reason = "expired"
                    job.cancel.set()
            self.pairing.rotate()

    def maintenance(self):
        session = self.pairing.session
        if not self.pairing.active(session):
            self.rotate(session)

    def start(self, session, request):
        contract.validate(request)
        with self.lock:
            if self.closed or not self.pairing.active(session):
                raise PermissionError
            if self.jobs:
                raise Busy
            job = Job(session, request)
            self.jobs[job.name] = job
            job.thread = threading.Thread(target=self._execute, args=(job,), name="local-revision")
            job.thread.start()
            return job

    def stop(self, session, name, reason="stopped"):
        with self.lock:
            if not self.pairing.active(session):
                return False
            job = self.jobs.get(name)
            if not job or job.session != session or job.terminal:
                return False
            if not job.cancel.is_set():
                job.reason = reason
            job.cancel.set()
            return True

    def delete(self, name):
        with self.lock:
            if name in self.jobs:
                raise Busy
            self.history.delete(name)

    def close(self):
        with self.lock:
            self.closed = True
            pending = list(self.jobs.values())
            for job in pending:
                job.reason = "stopped"
                job.cancel.set()
            self.pairing.clear()
        process.terminate_all()
        for job in pending:
            job.thread.join()

    def _execute(self, job):
        t0 = time.monotonic()
        state, code, text = "failed", "engine_failed", ""
        report = gates.pending()
        saved = False
        data = job.data
        shot = data["snapshot"]
        meta = {"run_id": job.name, "started_at": datetime.now(timezone.utc).isoformat(),
                "baseline_sha": self.base, "overlay": self.overlay, "task": shot["task"],
                "engine": data["engine"], "state": "running", "settings": data["settings"],
                "conflict": False, "elapsed_ms": 0}
        source = contract.scope(shot)
        record = {"meta": meta, "candidate": {"text": "", "draft": True, "diff": []}, "gates": report}
        job.emit("status", state="running")
        try:
            unsafe = contract.sensitive(data)
            if unsafe:
                record["snapshot"] = {"task": shot["task"], "redacted": True}
                record["prompt"] = ""
                source = ""
            else:
                record["snapshot"] = {**shot, "scope_sha256": contract.digest(source), "facts": data["facts"]}
                record["prompt"] = engines.online_prompt(data["prompt"], source)
            self.history.save(record, create=True)
            saved = True
            if unsafe:
                raise engines.EngineError("unsafe_input")
            if job.cancel.is_set():
                raise engines.EngineError("stopped")
            adapter = self.engines[data["engine"]]
            stream = iter(adapter.run(record["prompt"], job.cancel))
            try:
                for piece in stream:
                    if job.cancel.is_set():
                        raise engines.EngineError("stopped")
                    if not isinstance(piece, str) or not piece or len(text) + len(piece) > gates.MAX_OUTPUT:
                        raise engines.EngineError("invalid_output")
                    if is_sensitive(piece):
                        raise engines.EngineError("unsafe_output")
                    text += piece
                    job.emit("delta", text=piece)
            finally:
                if hasattr(stream, "close"):
                    stream.close()
            if not text.strip() or is_sensitive(text):
                raise engines.EngineError("unsafe_output")
            if not job.cancel.is_set():
                job.emit("status", state="checking")
                report = gates.check(shot["task"], source, text, data["facts"])
                conflict = any(layer.get("conflict") or any(
                    "conflict" in row["code"].lower() for row in layer["findings"])
                    for layer in (report["upstream"], report["personal"]))
                meta["conflict"] = bool(conflict)
                if conflict or report["status"] == "BLOCKED":
                    state, code = "blocked", "conflict" if conflict else "gate_blocked"
                else:
                    state, code = "completed", ""
        except engines.EngineError as exc:
            code = exc.code if exc.code in SAFE_ERRORS else "engine_failed"
            if code == "unsafe_output":
                text = ""
        except Exception:
            code = "engine_failed" if saved else "storage_failed"
        finally:
            with self.lock:
                if not self.closed and not self.pairing.active(job.session) and not job.cancel.is_set():
                    job.reason = "expired"
                    job.cancel.set()
                if job.cancel.is_set():
                    code = job.reason
                    state = "stopped" if code == "stopped" else "failed"
                if saved:
                    try:
                        meta.update(state=state, elapsed_ms=round((time.monotonic() - t0) * 1000), code=code)
                        record["candidate"] = {"text": text, "draft": state != "completed",
                                               "diff": contract.diff(source, text) if text else []}
                        record["gates"] = report
                        self.history.save(record)
                    except Exception:
                        state, code = "failed", "storage_failed"
                job.terminal = True
                self.jobs.pop(job.name, None)
                job.emit("terminal", state=state, **({"code": code} if code else {}))
