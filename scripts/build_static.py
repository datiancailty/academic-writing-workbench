"""Build a self-contained, offline page only from reviewed inputs and outputs."""
import sys
sys.dont_write_bytecode = True
from pathlib import Path

_here = Path(__file__).absolute().parent
if any(p.is_symlink() for p in [*reversed(_here.parents), _here, _here / "check_public_hygiene.py"]):
    sys.exit("BLOCKED script-link")

import argparse
import json
from base64 import b64encode
from hashlib import sha256
import os
import re
import subprocess
import tempfile
from check_public_hygiene import ROOT, Blocked, check, checked_path, digest, read_bytes, unique_pairs
checked_path(ROOT, "scripts/source_data.py")
checked_path(ROOT, "scripts/sync_upstream.py")
from source_data import dumps, load_rules, load_sources, parse_sources
from sync_upstream import candidate_folder, check_licenses, summarize, validate

ASSETS = ("engine.js", "model.js", "ingest.js", "review.js", "connection.js", "online.js", "app.js")
CONNECT = "connect-src http://127.0.0.1:* http://localhost:*"
BASE = 'const base = "http://127.0.0.1:" + port + "/";'
REQUEST = 'fetch(base + "api/" + route, {'


def csp_hash(text):
    return "'sha256-" + b64encode(sha256(text.encode()).digest()).decode() + "'"


def assemble(root, sources, data, rules):
    def asset(name):
        raw = read_bytes(root, "scripts/static/" + name)
        return raw.decode("utf-8").replace("\r\n", "\n").replace("\r", "\n")

    license_text = sources["LICENSE"].decode("utf-8")
    style = asset("paper.css")
    code = "\n".join(asset(name) for name in ASSETS)
    if "</script" in code.lower() or "</style" in style.lower() or "-->" in license_text:
        raise Blocked("inline-content-boundary")
    review_slots = json.loads(read_bytes(root, "custom_prompts/overlays/review-slots.json"),
                              object_pairs_hook=unique_pairs)
    if set(review_slots) != set(rules["tasks"]) | set(rules["additions"]):
        raise Blocked("review-task-map")
    for lang in ("zh", "en"):
        for task in data[lang]["tasks"]:
            ids = review_slots[task["id"]]
            count = len(re.findall(r"\{\{[^}]+\}\}", task["template"]))
            if not ids or len(ids) != len(set(ids)) or not set(ids) <= {f"f{i}" for i in range(count)}:
                raise Blocked("review-field-map")
    if review_slots["ADD-B"] != ["a0"] or review_slots["ADD-C"] != ["a0", "a1"]:
        raise Blocked("review-addition-map")
    payload = dumps({"data": data, "pack": rules, "reviewSlots": review_slots}).replace("<", "\\u003c").replace(">", "\\u003e").replace("&", "\\u0026")
    policy = ("default-src 'none'; " + CONNECT + "; object-src 'none'; base-uri 'none'; "
              "form-action 'none'; frame-src 'none'; worker-src 'none'; script-src " +
              csp_hash(code) + "; style-src " + csp_hash(style))
    slots = {"STYLE": style, "APP": code, "POLICY": policy, "DATA": payload, "LICENSE": license_text}
    skeleton = asset("shell.html")
    if sorted(re.findall(r"@@([A-Z]+)@@", skeleton)) != sorted(slots):
        raise Blocked("layout-slots")
    page = re.sub(r"@@([A-Z]+)@@", lambda match: slots[match.group(1)], skeleton)
    forbidden = r"(?:https?:|wss?:)//|<script\b[^>]*\bsrc\s*=|\b(?:fetch|import|sendBeacon|importScripts)\s*\(|" \
                r"\b(?:XMLHttpRequest|EventSource|WebSocket|localStorage|sessionStorage|indexedDB|serviceWorker)\b|" \
                r"\b(?:src|href|action|formaction)\s*=\s*[\"']|@import\s|\burl\s*\("
    # The sole fetch call and its fixed loopback URL must occur exactly once in the transport.
    transport = asset("connection.js")
    if any(page.count(x) != 1 for x in (CONNECT, BASE, REQUEST)) or any(
            x not in transport for x in (BASE, REQUEST, 'targetAddressSpace: "loopback"', 'redirect: "error"')):
        raise Blocked("local-transport-contract")
    inspected = page.replace(CONNECT, "").replace(BASE, "").replace(REQUEST, "")
    if re.search(forbidden, inspected, re.I) or re.search(r"\bfetch\b", inspected):
        raise Blocked("external-or-persistent-capability")
    return {"web/LICENSE": sources["LICENSE"], "web/index.html": page.encode()}


def materialize(root, files):
    local = checked_path(root, ".local", directory=True)
    target = checked_path(root, "web", directory=True, missing=True)
    if target.exists():
        if {p.name for p in target.iterdir()} != {"LICENSE", "index.html"}:
            raise Blocked("existing-web-tree")
        if all(read_bytes(root, name) == data for name, data in files.items()):
            print("Existing artifacts match byte for byte.")
            return
        raise Blocked("existing-artifact-conflict")
    with tempfile.TemporaryDirectory(dir=local) as temp:
        pending = Path(temp) / "web"
        pending.mkdir(mode=0o755)
        for name, content in files.items():
            path = pending / Path(name).name
            with path.open("xb") as output:
                output.write(content)
        actual = {name: read_bytes(Path(temp), name) for name in files}
        if actual != files:
            raise Blocked("staged-bytes")
        check(root, products=actual, require_web=True)
        if os.path.lexists(target):
            raise Blocked("destination-changed")
        os.rename(pending, target)


def build(root, candidate=None, inspect=False):
    check(root)
    sources = load_sources(root, candidate_folder(candidate))
    check_licenses(sources, root)
    data = parse_sources(sources)
    rules = load_rules(root)
    report = validate(data, rules, root)
    summarize(report)
    if any(item["code"] in ("license", "digest-unavailable") for item in report["issues"]):
        raise Blocked("integrity")
    files = assemble(root, sources, data, rules)
    if inspect:
        for name, content in files.items():
            print("Review only", name, digest(content))
    check(root, products=files, require_web=True)
    if not inspect:
        materialize(root, files)
        check(root, require_web=True)
        print("Offline files verified. Open web/index.html.")
    return 0


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--candidate", help="Use an explicitly selected, isolated upstream snapshot.")
    parser.add_argument("--inspect", action="store_true", help="Show proposed digests without writing an artifact.")
    args = parser.parse_args()
    try:
        return build(ROOT, args.candidate, args.inspect)
    except Blocked as exc:
        print("BLOCKED build", str(exc), file=sys.stderr)
    except (OSError, ValueError, LookupError, TypeError, subprocess.SubprocessError) as exc:
        print("BLOCKED build-input", type(exc).__name__, file=sys.stderr)
    return 1


if __name__ == "__main__":
    sys.exit(main())
