"""Run synthetic development checks in memory and in fresh, ignored fixtures."""
import sys
sys.dont_write_bytecode = True
from pathlib import Path

_here = Path(__file__).absolute().parent
if any(p.is_symlink() for p in [*reversed(_here.parents), _here, _here / "check_public_hygiene.py"]):
    sys.exit("BLOCKED script-link")

import io
import subprocess
import tarfile
import zipfile
from base64 import b64encode
from check_public_hygiene import ROOT, Blocked, checked_path
checked_path(ROOT, "scripts/source_data.py")
checked_path(ROOT, "scripts/sync_upstream.py")
checked_path(ROOT, "scripts/test_hygiene.py")
from source_data import BUILDER, SOURCE_FILES, dumps, load_rules, load_sources, parse_sources
from sync_upstream import candidate_folder, check_licenses, store_candidate, unpack, validate
from test_hygiene import content_test, ignore_test, policy_test, temp_root


def archive(inputs, *, link=False):
    out = io.BytesIO()
    with tarfile.open(fileobj=out, mode="w:gz") as tar:
        for key, data in inputs.items():
            item = tarfile.TarInfo("public-main/" + key)
            if link and key == "LICENSE":
                item.type = tarfile.SYMTYPE
                item.linkname = "../unavailable"
            else:
                item.size = len(data)
            tar.addfile(item, io.BytesIO(data))
    return out.getvalue()


def manifest_test(inputs):
    mirror = unpack(archive(inputs))
    assert mirror == inputs
    with temp_root() as tmp:
        root = Path(tmp)
        (root / ".local").mkdir()
        key = store_candidate(mirror, root)
        assert key == store_candidate(mirror, root)
        assert load_sources(root, candidate_folder(key)) == inputs
        assert not (root / "upstream").exists()
    for invalid in [archive(inputs, link=True), archive({"../outside": b"synthetic"}),
                    archive({SOURCE_FILES[0]: b"synthetic"})]:
        try:
            unpack(invalid)
        except Blocked:
            continue
        raise AssertionError("invalid archive accepted")
    changed = dict(inputs)
    name = BUILDER + "index.html"
    changed[name] = changed[name].replace("本次篇幅与语言".encode(), "本次语言与篇幅".encode())
    report = validate(parse_sources(changed), load_rules())
    assert any(item["id"] == "2.3" and item["code"] == "f1.context" for item in report["issues"])
    assert load_sources() == inputs
    print("sync isolated-replay=OK unsafe-archives=3 controlled-change=located mirror-inputs=unchanged")


def docx_fixture():
    data = io.BytesIO()
    with zipfile.ZipFile(data, "w", zipfile.ZIP_DEFLATED) as zipped:
        zipped.writestr("word/document.xml", "<w:document><w:body><w:p><w:r><w:t>A &amp; B</w:t></w:r></w:p>"
                        "<w:p><w:r><w:t>第二段</w:t></w:r></w:p></w:body></w:document>")
    return b64encode(data.getvalue()).decode()


def run():
    if not __debug__:
        raise SystemExit("Run development assertions without optimization.")
    ignore_test()
    content_test()
    policy_test()
    inputs = load_sources()
    check_licenses(inputs)
    manifest_test(inputs)
    payload = {"html": inputs[BUILDER + "index.html"].decode(), "data": parse_sources(inputs),
               "pack": load_rules(), "docx": docx_fixture()}
    for filename in ("scripts/native_oracle.cjs", "scripts/static/engine.js", "scripts/static/model.js", "scripts/static/ingest.js"):
        checked_path(ROOT, filename)
    sys.stdout.flush()
    return subprocess.run(["node", str(checked_path(ROOT, "scripts/regression.cjs"))],
                          input=dumps(payload).encode(), cwd=ROOT, timeout=120).returncode


if __name__ == "__main__":
    sys.exit(run())
