"""Small, local-only process-group runner used by the bridge.

The runner deliberately keeps the transport narrow: a fixed argument vector,
one UTF-8 prompt on standard input, and line-oriented standard output.  It
never invokes a shell and never exposes standard error to the caller.
"""

from __future__ import annotations

import errno
import math
import os
import selectors
import signal
import stat
import subprocess
import tempfile
import threading
import time
from pathlib import Path

from .privacy import scratch_parent


MAX_OUTPUT_BYTES = 4 * 1024 * 1024
MAX_LINE_BYTES = 2 * 1024 * 1024
_IO_CHUNK = 64 * 1024
_SELECT_TICK = 0.05
_KILL_WAIT = 1.0

_FAILURE_CODES = frozenset(
    {
        "stopped",
        "timeout",
        "spawn_failed",
        "engine_failed",
        "invalid_output",
        "output_limit",
    }
)
_REASON_PRIORITY = {
    "engine_failed": 10,
    "invalid_output": 20,
    "output_limit": 20,
    "timeout": 30,
    "stopped": 40,
}


class ProcessFailure(Exception):
    """A deliberately terse, safe-to-display process failure."""

    def __init__(self, code: str):
        if code not in _FAILURE_CODES:
            code = "engine_failed"
        self.code = code
        super().__init__(code)


class _ActiveRun:
    __slots__ = (
        "process",
        "pgid",
        "active",
        "reason",
        "term_sent",
        "term_at",
        "kill_sent",
        "kill_at",
    )

    def __init__(self, process: subprocess.Popen):
        self.process = process
        self.pgid = process.pid
        self.active = True
        self.reason: str | None = None
        self.term_sent = False
        self.term_at: float | None = None
        self.kill_sent = False
        self.kill_at: float | None = None


shutdown_requested = threading.Event()
_ACTIVE_LOCK = threading.RLock()
_ACTIVE: dict[int, _ActiveRun] = {}


def _get_reason(run: _ActiveRun) -> str | None:
    with _ACTIVE_LOCK:
        return run.reason


def _set_reason(run: _ActiveRun, code: str) -> None:
    if code not in _FAILURE_CODES:
        code = "engine_failed"
    with _ACTIVE_LOCK:
        old = run.reason
        if old is None or _REASON_PRIORITY.get(code, 0) > _REASON_PRIORITY.get(old, 0):
            run.reason = code


def _send_signal(run: _ActiveRun, sig: int) -> None:
    """Signal the dedicated group, with a direct-parent fallback."""

    try:
        os.killpg(run.pgid, sig)
        return
    except ProcessLookupError:
        pass
    except (PermissionError, OSError):
        pass

    # A child that deliberately changes its own process group is outside the
    # normal contract, but the direct parent should still be reaped safely.
    try:
        if run.process.poll() is None:
            run.process.send_signal(sig)
    except (OSError, ValueError):
        pass


def _group_exists(pgid: int) -> bool:
    try:
        os.killpg(pgid, 0)
    except ProcessLookupError:
        return False
    except OSError as exc:
        if exc.errno in (errno.ESRCH, errno.EINVAL):
            return False
        return True
    return True


def _request_stop(run: _ActiveRun, code: str) -> None:
    send = False
    now = time.monotonic()
    with _ACTIVE_LOCK:
        if not run.active:
            return
        old = run.reason
        if old is None or _REASON_PRIORITY.get(code, 0) > _REASON_PRIORITY.get(old, 0):
            run.reason = code if code in _FAILURE_CODES else "engine_failed"
        if not run.term_sent:
            run.term_sent = True
            run.term_at = now
            send = True
    if send:
        _send_signal(run, signal.SIGTERM)


def _mark_kill(run: _ActiveRun) -> bool:
    now = time.monotonic()
    with _ACTIVE_LOCK:
        if not run.active or run.kill_sent:
            return False
        run.kill_sent = True
        run.kill_at = now
    _send_signal(run, signal.SIGKILL)
    return True


def _terminate_active(run: _ActiveRun, grace: float) -> None:
    """Finish a run after TERM, escalating to KILL without waiting on pipes."""

    if not run.term_sent:
        _request_stop(run, _get_reason(run) or "engine_failed")

    term_at = run.term_at or time.monotonic()
    term_deadline = term_at + grace
    while _group_exists(run.pgid) and time.monotonic() < term_deadline:
        time.sleep(min(_SELECT_TICK, max(0.001, term_deadline - time.monotonic())))

    if _group_exists(run.pgid):
        _mark_kill(run)

    # Reap only the process we spawned.  Descendants are handled by killpg;
    # closing our pipe ends below prevents an escaped descendant from blocking
    # this service forever.
    try:
        run.process.wait(timeout=0.2)
    except (subprocess.TimeoutExpired, OSError):
        _send_signal(run, signal.SIGKILL)
        try:
            run.process.wait(timeout=0.2)
        except (subprocess.TimeoutExpired, OSError):
            pass


def terminate_all() -> None:
    """Request safe termination of every currently active process group."""

    with _ACTIVE_LOCK:
        runs = tuple(_ACTIVE.values())
    for run in runs:
        _request_stop(run, "stopped")


def run_helper(argv, *, cwd, env, stdin, stdout, stderr, timeout, start_new_session, close_fds):
    """Coordinate short, non-interactive probes and gates with bridge shutdown."""
    if not start_new_session or not close_fds or stdin != subprocess.DEVNULL:
        raise ValueError("unsafe_helper")
    with _ACTIVE_LOCK:
        if shutdown_requested.is_set():
            raise subprocess.SubprocessError("stopped")
        child = subprocess.Popen(argv, shell=False, cwd=cwd, env=env, stdin=stdin, stdout=stdout,
                                 stderr=stderr, start_new_session=True, close_fds=True)
        run = _ActiveRun(child)
        _ACTIVE[id(run)] = run
    try:
        deadline = time.monotonic() + timeout
        while not shutdown_requested.is_set() and _get_reason(run) is None:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise subprocess.TimeoutExpired("local helper", timeout)
            try:
                out, err = child.communicate(timeout=min(remaining, 0.1))
            except subprocess.TimeoutExpired:
                continue
            if shutdown_requested.is_set() or _get_reason(run) or _group_exists(run.pgid):
                break
            return subprocess.CompletedProcess(argv, child.returncode, out, err)
        raise subprocess.SubprocessError("stopped")
    finally:
        if child.poll() is None or _group_exists(run.pgid):
            _terminate_active(run, 0.7)
        with _ACTIVE_LOCK:
            run.active = False
            _ACTIVE.pop(id(run), None)
        for stream in (child.stdout, child.stderr):
            if stream is not None:
                stream.close()


def _create_workdir() -> Path:
    path = Path(tempfile.mkdtemp(prefix=".bridge-process-", dir=scratch_parent()))
    try:
        os.chmod(path, 0o500)
    except OSError:
        try:
            os.chmod(path, 0o700)
            os.rmdir(path)
        except OSError:
            pass
        raise
    return path


def _remove_workdir(path: Path | None) -> None:
    if path is None:
        return
    try:
        meta = os.lstat(path)
        if not stat.S_ISDIR(meta.st_mode):
            return
        os.chmod(path, 0o700)
        os.rmdir(path)
    except OSError:
        # The directory is intentionally expected to be empty.  Never recurse
        # into it or remove a path that no longer names our directory.
        pass


def _close_stream(
    selector: selectors.BaseSelector | None,
    streams: dict[str, object],
    fds: dict[str, int],
    kind: str,
) -> None:
    fd = fds.pop(kind, None)
    if fd is not None and selector is not None:
        try:
            selector.unregister(fd)
        except (KeyError, OSError):
            pass
    stream = streams.pop(kind, None)
    if stream is not None:
        try:
            stream.close()
        except OSError:
            pass


def _append_stdout(data: bytes, state: dict[str, object]) -> list[str]:
    total = int(state["total"]) + len(data)
    state["total"] = total
    if total > MAX_OUTPUT_BYTES:
        raise ProcessFailure("output_limit")

    line = state["line"]
    assert isinstance(line, bytearray)
    lines: list[str] = []
    rest = data
    while rest:
        split = rest.find(b"\n")
        if split < 0:
            line.extend(rest)
            if len(line) > MAX_LINE_BYTES:
                raise ProcessFailure("output_limit")
            break

        line.extend(rest[:split])
        if len(line) > MAX_LINE_BYTES:
            raise ProcessFailure("output_limit")
        raw = bytes(line)
        line.clear()
        if raw.endswith(b"\r"):
            raw = raw[:-1]
        try:
            lines.append(raw.decode("utf-8"))
        except UnicodeDecodeError:
            raise ProcessFailure("invalid_output") from None
        rest = rest[split + 1 :]
    return lines


def _finish_stdout(state: dict[str, object]) -> str | None:
    line = state["line"]
    assert isinstance(line, bytearray)
    if not line:
        return None
    if len(line) > MAX_LINE_BYTES:
        raise ProcessFailure("output_limit")
    raw = bytes(line)
    line.clear()
    if raw.endswith(b"\r"):
        raw = raw[:-1]
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        raise ProcessFailure("invalid_output") from None


def _as_nonnegative_finite(value: float, code: str) -> float:
    try:
        result = float(value)
    except (TypeError, ValueError, OverflowError):
        raise ProcessFailure(code) from None
    if not math.isfinite(result) or result < 0:
        raise ProcessFailure(code)
    return result


def _cancelled(cancel: threading.Event) -> bool:
    if shutdown_requested.is_set():
        return True
    try:
        return bool(cancel.is_set())
    except Exception:
        return False


def iter_lines(
    argv: tuple[str, ...],
    prompt: str,
    env: dict[str, str],
    cancel: threading.Event,
    *,
    timeout: float = 600.0,
    grace: float = 0.7,
):
    """Run a fixed command in a private process group and yield UTF-8 lines.

    The function is a generator: process creation starts on first iteration.
    Standard input is multiplexed with stdout/stderr through non-blocking
    descriptors, so a large prompt cannot starve output or cancellation.
    """

    process = None
    run: _ActiveRun | None = None
    workdir: Path | None = None
    selector: selectors.BaseSelector | None = None
    streams: dict[str, object] = {}
    fds: dict[str, int] = {}
    grace_value = 0.7
    cleaned = False
    completed = False

    try:
        if not isinstance(argv, tuple) or not argv:
            raise ProcessFailure("spawn_failed")
        nul = chr(0)
        if any(not isinstance(item, str) or nul in item for item in argv):
            raise ProcessFailure("spawn_failed")
        if not isinstance(prompt, str):
            raise ProcessFailure("spawn_failed")
        if not isinstance(env, dict):
            raise ProcessFailure("spawn_failed")
        if any(
            not isinstance(key, str)
            or not isinstance(value, str)
            or nul in key
            or nul in value
            for key, value in env.items()
        ):
            raise ProcessFailure("spawn_failed")
        try:
            prompt_bytes = prompt.encode("utf-8")
        except UnicodeEncodeError:
            raise ProcessFailure("invalid_output") from None
        timeout_value = _as_nonnegative_finite(timeout, "timeout")
        grace_value = _as_nonnegative_finite(grace, "spawn_failed")

        if _cancelled(cancel):
            raise ProcessFailure("stopped")

        try:
            workdir = _create_workdir()
        except OSError:
            raise ProcessFailure("spawn_failed") from None

        if _cancelled(cancel):
            raise ProcessFailure("stopped")

        try:
            process = subprocess.Popen(
                argv,
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                cwd=os.fspath(workdir),
                env=dict(env),
                shell=False,
                close_fds=True,
                start_new_session=True,
                bufsize=0,
            )
        except Exception:
            raise ProcessFailure("spawn_failed") from None

        run = _ActiveRun(process)
        with _ACTIVE_LOCK:
            _ACTIVE[id(run)] = run

        selector = selectors.DefaultSelector()
        streams = {"stdin": process.stdin, "stdout": process.stdout, "stderr": process.stderr}
        for kind, events in (
            ("stdin", selectors.EVENT_WRITE),
            ("stdout", selectors.EVENT_READ),
            ("stderr", selectors.EVENT_READ),
        ):
            stream = streams[kind]
            if stream is None:
                raise ProcessFailure("engine_failed")
            fd = stream.fileno()
            os.set_blocking(fd, False)
            fds[kind] = fd
            selector.register(fd, events, kind)

        if not prompt_bytes:
            _close_stream(selector, streams, fds, "stdin")

        state: dict[str, object] = {"total": 0, "line": bytearray()}
        input_pos = 0
        started = time.monotonic()
        deadline = started + timeout_value
        parent_code: int | None = None
        parent_exit_at: float | None = None

        while True:
            now = time.monotonic()
            if _cancelled(cancel):
                _request_stop(run, "stopped")

            polled = process.poll()
            if polled is not None and parent_code is None:
                parent_code = polled
                parent_exit_at = now
                _close_stream(selector, streams, fds, "stdin")

            reason = _get_reason(run)
            if reason is None:
                if polled is None and now >= deadline:
                    _request_stop(run, "timeout")
                    reason = _get_reason(run)
                elif (
                    polled is not None
                    and "stdout" not in streams
                    and "stderr" not in streams
                ):
                    break
                elif (
                    polled is not None
                    and parent_exit_at is not None
                    and now >= parent_exit_at + grace_value
                ):
                    _request_stop(run, "engine_failed")
                    reason = _get_reason(run)

            if reason is not None:
                if not run.term_sent:
                    _request_stop(run, reason)
                term_at = run.term_at or now
                if now >= term_at + grace_value and not run.kill_sent:
                    _mark_kill(run)
                if run.kill_sent:
                    kill_at = run.kill_at or now
                    if not _group_exists(run.pgid) or now >= kill_at + _KILL_WAIT:
                        break
                elif not _group_exists(run.pgid) and process.poll() is not None:
                    break

            if reason is None:
                wait_for = _SELECT_TICK
                if polled is None:
                    wait_for = min(wait_for, max(0.0, deadline - now))
                elif parent_exit_at is not None:
                    wait_for = min(wait_for, max(0.0, parent_exit_at + grace_value - now))
            elif run.kill_sent:
                wait_for = min(
                    _SELECT_TICK,
                    max(0.0, (run.kill_at or now) + _KILL_WAIT - now),
                )
            else:
                wait_for = min(
                    _SELECT_TICK,
                    max(0.0, (run.term_at or now) + grace_value - now),
                )

            if not fds:
                time.sleep(max(0.001, wait_for))
                continue
            try:
                events = selector.select(wait_for)
            except OSError:
                _request_stop(run, "engine_failed")
                continue

            for key, _mask in events:
                kind = key.data
                fd = key.fd
                if kind == "stdin":
                    if input_pos >= len(prompt_bytes):
                        _close_stream(selector, streams, fds, "stdin")
                        continue
                    try:
                        count = os.write(fd, prompt_bytes[input_pos : input_pos + _IO_CHUNK])
                    except (BrokenPipeError, ConnectionResetError, OSError) as exc:
                        if isinstance(exc, OSError) and exc.errno not in (
                            errno.EPIPE,
                            errno.ECONNRESET,
                            errno.EBADF,
                            errno.EAGAIN,
                            errno.EWOULDBLOCK,
                            errno.EINTR,
                        ):
                            _request_stop(run, "engine_failed")
                        if not isinstance(exc, OSError) or exc.errno not in (
                            errno.EAGAIN,
                            errno.EWOULDBLOCK,
                            errno.EINTR,
                        ):
                            _close_stream(selector, streams, fds, "stdin")
                    else:
                        if count <= 0:
                            _request_stop(run, "engine_failed")
                            _close_stream(selector, streams, fds, "stdin")
                        else:
                            input_pos += count
                            if input_pos >= len(prompt_bytes):
                                _close_stream(selector, streams, fds, "stdin")
                    continue

                try:
                    data = os.read(fd, _IO_CHUNK)
                except (BlockingIOError, InterruptedError):
                    continue
                except OSError:
                    _request_stop(run, "engine_failed")
                    _close_stream(selector, streams, fds, kind)
                    continue

                if not data:
                    _close_stream(selector, streams, fds, kind)
                    continue
                if kind == "stderr":
                    continue
                try:
                    lines = _append_stdout(data, state)
                except ProcessFailure as failure:
                    _request_stop(run, failure.code)
                    continue
                if _get_reason(run) is None:
                    for line in lines:
                        if _get_reason(run) is None:
                            yield line

        if _get_reason(run) is None and "stdout" not in streams:
            try:
                last_line = _finish_stdout(state)
            except ProcessFailure as failure:
                _request_stop(run, failure.code)
            else:
                if last_line is not None and _get_reason(run) is None:
                    yield last_line

        reason = _get_reason(run)
        if reason is None and parent_code not in (None, 0):
            _set_reason(run, "engine_failed")
            reason = _get_reason(run)

        # A successful leader can leave descendants in the same group.  Check
        # and clean that group before declaring success.
        if _group_exists(run.pgid):
            _request_stop(run, reason or "engine_failed")
        if _get_reason(run) is not None or _group_exists(run.pgid):
            _terminate_active(run, grace_value)
        else:
            try:
                process.wait(timeout=0.2)
            except (subprocess.TimeoutExpired, OSError):
                _request_stop(run, "engine_failed")
                _terminate_active(run, grace_value)
        cleaned = True

        reason = _get_reason(run)
        if reason is not None:
            raise ProcessFailure(reason)
        if parent_code not in (None, 0):
            raise ProcessFailure("engine_failed")
        completed = True
    finally:
        if run is not None:
            if not cleaned:
                if _get_reason(run) is None:
                    _request_stop(run, "engine_failed")
                _terminate_active(run, grace_value)
            with _ACTIVE_LOCK:
                run.active = False
                _ACTIVE.pop(id(run), None)
        for kind in tuple(streams):
            _close_stream(selector, streams, fds, kind)
        if selector is not None:
            try:
                selector.close()
            except OSError:
                pass
        _remove_workdir(workdir)
