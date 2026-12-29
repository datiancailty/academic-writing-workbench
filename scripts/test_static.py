"""Exercise the reviewed artifact in a Node DOM fixture without a browser or network."""
import sys
sys.dont_write_bytecode = True
from pathlib import Path

_here = Path(__file__).absolute().parent
if any(p.is_symlink() for p in [*reversed(_here.parents), _here, _here / "check_public_hygiene.py"]):
    sys.exit("BLOCKED script-link")

import subprocess
import json
from check_public_hygiene import ROOT, Blocked, check, checked_path, read_bytes


def main():
    try:
        check(ROOT, require_web=True)
        if read_bytes(ROOT, "web/LICENSE") != read_bytes(ROOT, "upstream/LICENSE"):
            raise Blocked("license")
        page = read_bytes(ROOT, "web/index.html")
        if read_bytes(ROOT, "web/LICENSE") not in page:
            raise Blocked("license-source")
        runner = checked_path(ROOT, "scripts/test_static.cjs")
        subprocess.run(["node", str(runner)], input=page, cwd=ROOT, timeout=90, check=True)
        checked_path(ROOT, "scripts/native_oracle.cjs")
        product = checked_path(ROOT, "scripts/test_product.cjs")
        upstream = read_bytes(ROOT, "upstream/docs/builder/index.html")
        bundle = json.dumps({"html": upstream.decode(), "page": page.decode()}, ensure_ascii=False).encode()
        subprocess.run(["node", str(product)], input=bundle, cwd=ROOT, timeout=90, check=True)
        review = checked_path(ROOT, "scripts/test_review.cjs")
        checked_path(ROOT, "scripts/static/review.js")
        return subprocess.run(["node", str(review)], cwd=ROOT, timeout=90).returncode
    except (Blocked, OSError, subprocess.SubprocessError):
        print("BLOCKED static fixture", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
