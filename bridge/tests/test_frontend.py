"""Pair the generated page's JS with the real loopback service and the controlled test adapter."""
from pathlib import Path
import json
import subprocess
import tempfile
import threading
import unittest

from bridge.history import History
from bridge.privacy import ROOT, scratch_parent
from bridge.server import LocalHTTP
from bridge.service import Workbench
from bridge.engines import GeminiCliAdapter
from scripts.check_public_hygiene import read_bytes, checked_path
from .test_api import Controlled


def exercise(page):
    with tempfile.TemporaryDirectory(dir=scratch_parent(), prefix="paper-ui-") as directory:
        engine = Controlled()
        code = []
        app = Workbench(code.append, history=History(Path(directory).resolve()),
                        adapters={"codex": engine, "gemini": GeminiCliAdapter()})
        with LocalHTTP(0, app) as httpd:
            thread = threading.Thread(target=httpd.serve_forever, args=(0.03,))
            thread.start()
            try:
                data = {"page": page.decode(), "code": code[0], "port": httpd.server_port}
                p = subprocess.run(["node", str(checked_path(ROOT, "scripts/test_online.cjs"))],
                                   input=json.dumps(data, ensure_ascii=False).encode(), capture_output=True,
                                   cwd=ROOT, timeout=40)
                if p.returncode:
                    detail = p.stderr.decode(errors="replace").strip().splitlines()[-1:]
                    if detail and detail[0].startswith("online fixture failed"):
                        raise AssertionError(detail[0][:80])
                    raise AssertionError("online fixture failed")
                if engine.calls != 2 or len(app.history.list()) != 1 or len(code) != 2:
                    raise AssertionError("online isolation")
                return p.stdout.decode().strip()
            finally:
                httpd.shutdown()
                app.close()
                thread.join(3)


class Frontend(unittest.TestCase):
    def test_built_page_online(self):
        summary = exercise(read_bytes(ROOT, "web/index.html"))
        self.assertIn("apply=OK", summary)
        self.assertIn("offline=OK", summary)
