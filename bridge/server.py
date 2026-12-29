"""IPv4 loopback only. Static navigation and authenticated API requests have separate policies."""
import argparse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
import queue
import re
import select
import signal
import socket
import sys
import threading
import time
from urllib.parse import parse_qsl, urlsplit

from . import contract, gates
from .history import InvalidRecord
from .privacy import ROOT
from .service import Workbench, Busy
from scripts.check_public_hygiene import read_bytes, unique_pairs, load_policy, digest

PREFIX = "/" + "api/"
ROUTES = {
    "health": {"GET", "POST"},
    "engines/status": {"GET", "POST"},
    "runs": {"GET", "POST"},
    "run": {"POST"},
    "gate/check": {"POST"},
    "disconnect": {"POST"},
}
PAGES_ORIGIN = "https://datiancailty.github.io"
TOKEN_HEADER = "X-Bridge-Token"
ALLOWED_HEADERS = {"content-type", TOKEN_HEADER.lower()}
QUERIES = {"lang", "task", "preset", "state", "theme", "chapters", "evidence", "takeover"}
SIZE_LIMIT = 1572864


class Reject(Exception):
    def __init__(self, status=400, reason="invalid_request"):
        self.status = status
        self.reason = reason


def port_number(value):
    if not re.fullmatch(r"[1-9][0-9]{0,4}", str(value)) or int(value) > 65535:
        raise ValueError("port")
    return int(value)


def trusted_origin(value):
    if not isinstance(value, str) or not value.isascii() or len(value) > 300:
        raise ValueError("origin")
    parsed = urlsplit(value)
    host = parsed.hostname
    loopback = host in ("localhost", "127.0.0.1")
    if (parsed.scheme not in (("http", "https") if loopback else ("https",))
            or not host or len(host) > 253 or not loopback and (
                "." not in host or not re.fullmatch(r"[a-z]{2,63}", host.rsplit(".", 1)[-1]))
            or any(not re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", label)
                   for label in host.split("."))):
        raise ValueError("origin")
    suffix = ""
    if parsed.port is not None:
        number = port_number(parsed.port)
        if number != (443 if parsed.scheme == "https" else 80):
            suffix = ":" + str(number)
    if value != parsed.scheme + "://" + host + suffix:
        raise ValueError("origin")
    return value


def api_route(path):
    if not path.startswith(PREFIX):
        raise Reject(404, "not_found")
    endpoint = path[len(PREFIX):]
    if endpoint in ROUTES:
        return endpoint, None, ROUTES[endpoint]
    match = re.fullmatch(r"runs/([0-9a-f]{32})", endpoint)
    if match:
        return "detail", match[1], {"GET", "POST", "DELETE"}
    match = re.fullmatch(r"run/([0-9a-f]{32})/stop", endpoint)
    if match:
        return "stop", match[1], {"POST"}
    raise Reject(404, "not_found")


def no_constant(value):
    raise ValueError("nonfinite")


def compact(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode()


class LocalHTTP(ThreadingHTTPServer):
    address_family = socket.AF_INET
    daemon_threads = False
    block_on_close = True
    request_queue_size = 12

    def __init__(self, port, workbench, allowed=(PAGES_ORIGIN,)):
        extra = {trusted_origin(item) for item in allowed}
        self._clients = set()
        self._clients_lock = threading.Lock()
        self.workbench = workbench
        super().__init__(("127.0.0.1", port), Handler)
        suffix = "" if self.server_port == 80 else ":" + str(self.server_port)
        self.hosts = {h + suffix for h in ("127.0.0.1", "localhost")}
        self.origins = {"http://" + h for h in self.hosts} | extra
        self.gate_slots = threading.BoundedSemaphore(2)

    def get_request(self):
        client, address = super().get_request()
        with self._clients_lock:
            self._clients.add(client)
        return client, address

    def close_request(self, request):
        with self._clients_lock:
            self._clients.discard(request)
        super().close_request(request)

    def server_close(self):
        # Interrupt idle or partial HTTP reads before joining the request threads.
        with self._clients_lock:
            pending = tuple(self._clients)
        for client in pending:
            try:
                client.shutdown(socket.SHUT_RDWR)
            except OSError:
                # The peer or the request thread may already have closed this connection.
                continue
        super().server_close()

    def handle_error(self, request, client_address):
        # Do not print exceptions, request lines, bodies or headers.
        pass

    def service_actions(self):
        self.workbench.maintenance()


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server_version = "Local"
    sys_version = ""
    timeout = 10

    def log_message(self, *args):
        pass

    def handle_expect_100(self):
        self._reply(417, {"error": "unsupported_expectation"})
        return False

    def send_error(self, code, *args):
        self._reply(code, {"error": "invalid_request"})

    def _header(self, name, *, optional=False):
        values = self.headers.get_all(name, [])
        if not values and optional:
            return None
        if len(values) != 1 or not values[0] or any(ord(c) < 32 or ord(c) >= 127 for c in values[0]):
            raise Reject(403, "invalid_header")
        return values[0]

    def _begin(self, status, mime, length=None, more=None):
        self.close_connection = True
        self.send_response_only(status)
        self.send_header("Content-Type", mime)
        self.send_header("Cache-Control", "no-store")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Vary", "Origin")
        self.send_header("Connection", "close")
        if length is not None:
            self.send_header("Content-Length", str(length))
        if getattr(self, "origin", None):
            self.send_header("Access-Control-Allow-Origin", self.origin)
        for key, value in (more or {}).items():
            self.send_header(key, value)
        self.end_headers()

    def _reply(self, status, value, headers=None):
        data = compact(value) if status != 204 else b""
        self._begin(status, "application/json; charset=utf-8", len(data) if status != 204 else None, headers)
        if getattr(self, "command", None) != "HEAD":
            self.wfile.write(data)

    def _static(self):
        if self.command != "GET":
            raise Reject(405, "method")
        path, sep, query = self.path.partition("?")
        files = {"/": "index.html", "/index.html": "index.html", "/LICENSE": "LICENSE"}
        if path not in files or "#" in self.path or len(query) > 1024:
            raise Reject(404, "not_found")
        if sep:
            pairs = parse_qsl(query, keep_blank_values=True, strict_parsing=True, max_num_fields=8)
            if (not pairs or path == "/LICENSE" or len({k for k, _ in pairs}) != len(pairs)
                    or any(k not in QUERIES or not re.fullmatch(r"[a-zA-Z0-9._-]{1,40}", v) for k, v in pairs)):
                raise Reject()
        if self.headers.get_all("Origin") and self._header("Origin") not in self.server.origins:
            raise Reject(403, "origin")
        name = "web/" + files[path]
        _, manifest, errors = load_policy(ROOT)
        content = read_bytes(ROOT, name)
        if errors or digest(content) != manifest.get(name):
            raise Reject(503, "static_unverified")
        mime = "text/plain" if path == "/LICENSE" else "text/html"
        self._begin(200, mime + "; charset=utf-8", len(content))
        self.wfile.write(content)

    def _preflight(self, methods):
        method = self._header("Access-Control-Request-Method")
        if method not in methods:
            raise Reject(405, "method")
        raw = self._header("Access-Control-Request-Headers", optional=True)
        requested = [v.strip().lower() for v in raw.split(",")] if raw else []
        pna = self._header("Access-Control-Request-Private-Network", optional=True)
        if (not set(requested).issubset(ALLOWED_HEADERS) or len(set(requested)) != len(requested)
                or pna not in (None, "true")):
            raise Reject(403, "preflight")
        headers = {"Access-Control-Allow-Methods": method, "Access-Control-Max-Age": "120",
                   "Access-Control-Allow-Private-Network": "true"}
        if requested:
            headers["Access-Control-Allow-Headers"] = ", ".join(requested)
        self._reply(204, None, headers)

    def _payload(self, length):
        if self.command != "POST" or length == 0:
            return {}
        if self._header("Content-Type").lower() not in ("application/json", "application/json; charset=utf-8"):
            raise Reject(415, "json_required")
        raw = self.rfile.read(length)
        if len(raw) != length:
            raise Reject()
        value = json.loads(raw.decode(), object_pairs_hook=unique_pairs, parse_constant=no_constant)
        if not isinstance(value, dict):
            raise Reject()
        # Check for lone surrogate escapes and reject floats that overflowed to infinity.
        compact(value)
        return value

    def _handle(self):
        self.origin = None
        self.close_connection = True
        if (self.client_address[0] != "127.0.0.1" or self._header("Host") not in self.server.hosts
                or self.request_version not in ("HTTP/1.1", "HTTP/1.0")
                or self.requestline != f"{self.command} {self.path} {self.request_version}"
                or not self.path.startswith("/") or self.path.startswith("//")
                or self.headers.defects or self.headers.get_all("Transfer-Encoding")
                or self.headers.get_all("Content-Encoding") or self.headers.get_all("Expect")):
            raise Reject(403, "unsafe_request")
        raw_size = self._header("Content-Length", optional=True) or "0"
        if not re.fullmatch(r"0|[1-9][0-9]{0,7}", raw_size):
            raise Reject()
        size = int(raw_size)
        if size > SIZE_LIMIT:
            raise Reject(413, "too_large")
        if size and self.command != "POST":
            raise Reject()
        if not self.path.startswith(PREFIX):
            return self._static()
        route, name, methods = api_route(self.path)
        origin = self._header("Origin")
        if origin not in self.server.origins:
            raise Reject(403, "origin")
        self.origin = origin
        if self.command == "OPTIONS":
            return self._preflight(methods)
        if self.command not in methods:
            raise Reject(405, "method")
        app = self.server.workbench
        if route != "health":
            session = app.pairing.authorize(origin, self._header(TOKEN_HEADER, optional=True))
            if not session:
                raise Reject(401, "pairing_required")
        data = self._payload(size)
        if data and route not in ("gate/check", "run"):
            raise Reject()
        if route == "health":
            return self._reply(200, {"ok": True})
        if route == "engines/status":
            return self._reply(200, {k: engine.status() for k, engine in app.engines.items()})
        if route == "disconnect":
            app.rotate(session)
            return self._reply(200, {"disconnected": True})
        if route == "gate/check":
            if set(data) != {"task", "source", "candidate", "facts"}:
                raise Reject()
            if not self.server.gate_slots.acquire(blocking=False):
                raise Busy
            try:
                result = gates.check(**data)
                if not contract.sensitive(data):
                    result["diff"] = contract.diff(data["source"], data["candidate"])
            finally:
                self.server.gate_slots.release()
            return self._reply(200, result)
        if route == "run":
            return self._stream(app.start(session, data))
        if route == "stop":
            if not app.stop(session, name):
                raise Reject(404, "not_running")
            return self._reply(202, {"stopping": True})
        if route == "runs":
            return self._reply(200, {"runs": app.history.list()})
        if route == "detail" and self.command == "DELETE":
            app.delete(name)
            return self._reply(200, {"deleted": True})
        if route == "detail":
            return self._reply(200, app.history.get(name))
        raise Reject(404, "not_found")

    def _stream(self, job):
        app = self.server.workbench
        terminal = False
        try:
            self._begin(200, "text/event-stream; charset=utf-8", more={"X-Accel-Buffering": "no"})
            last = time.monotonic()
            while True:
                if select.select([self.connection], [], [], 0)[0]:
                    # A closed peer or pipelined bytes end this single-request stream.
                    break
                try:
                    kind, fields = job.events.get(timeout=0.15)
                except queue.Empty:
                    if time.monotonic() - last >= 5:
                        self.wfile.write(b": waiting\n\n")
                        self.wfile.flush()
                        last = time.monotonic()
                    continue
                event = b"event: " + kind.encode() + b"\ndata: " + compact(fields) + b"\n\n"
                self.wfile.write(event)
                self.wfile.flush()
                last = time.monotonic()
                if kind == "terminal":
                    terminal = True
                    break
        except (OSError, TimeoutError):
            pass
        finally:
            if not terminal:
                app.stop(job.session, job.name, "disconnected")

    def _dispatch(self):
        try:
            self._handle()
        except Reject as exc:
            self._reply(exc.status, {"error": exc.reason})
        except Busy:
            self._reply(409, {"error": "busy"})
        except (FileNotFoundError, InvalidRecord, NotADirectoryError):
            self._reply(404, {"error": "not_found"})
        except PermissionError:
            self._reply(403, {"error": "forbidden"})
        except (ValueError, KeyError, TypeError, RecursionError, OverflowError):
            self._reply(422, {"error": "invalid_data"})
        except (ConnectionError, socket.timeout):
            pass
        except Exception:
            self._reply(500, {"error": "local_failure"})

    do_GET = do_POST = do_DELETE = do_OPTIONS = do_HEAD = do_PATCH = do_PUT = _dispatch
