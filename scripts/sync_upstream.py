"""Compare the read-only mirror or explicitly fetch an isolated public snapshot."""
import sys
sys.dont_write_bytecode = True
from pathlib import Path

_here = Path(__file__).absolute().parent
if any(p.is_symlink() for p in [*reversed(_here.parents), _here, _here / "check_public_hygiene.py"]):
    sys.exit("BLOCKED script-link")

import argparse
import io
import json
import os
from pathlib import PurePosixPath
import re
import subprocess
import tarfile
import tempfile
import urllib.request
from check_public_hygiene import ROOT, Blocked, checked_path, digest, read_bytes, unique_pairs
checked_path(ROOT, "scripts/source_data.py")
from source_data import BUILDER, SOURCE_FILES, dumps, load_rules, load_sources, parse_sources

ARCHIVE = "https://codeload.github.com/huh7i5/AI-prompts-writing/tar.gz/refs/heads/main"
LIMIT = 64 * 1024 * 1024


SOURCE = "https://github.com/huh7i5/AI-prompts-writing"
REVISION = "623141028eecee5277430339068b677cd466b808"


def mirror_git(directory, *args, timeout=30):
    # The public mirror never needs credentials, hooks or a user-defined URL rewrite.
    env = {"PATH": os.defpath, "LANG": "C", "GIT_CONFIG_NOSYSTEM": "1",
           "GIT_CONFIG_GLOBAL": os.devnull, "GIT_TERMINAL_PROMPT": "0",
           "GIT_OPTIONAL_LOCKS": "0", "GIT_NO_REPLACE_OBJECTS": "1"}
    command = ["git", "-c", "core.hooksPath=" + os.devnull, "-c", "core.fsmonitor=false",
               "-c", "core.autocrlf=false", "-c", "http.followRedirects=false", *args]
    result = subprocess.run(command, cwd=directory, env=env, stdin=subprocess.DEVNULL,
                            capture_output=True, timeout=timeout, check=True)
    return result.stdout


def verify_source_record(root=ROOT):
    source = json.loads(read_bytes(root, "UPSTREAM_SOURCE.json"), object_pairs_hook=unique_pairs)
    if (source["repository"] != SOURCE or source["branch"] != "main" or source["commit"] != REVISION
            or source["license"] != "MIT" or source["license_text"].encode() != read_bytes(root, "LICENSE")
            or source["restore_command"] != "python3 -B scripts/sync_upstream.py --restore"):
        raise Blocked("source-record")


def verify_mirror(root=ROOT):
    verify_source_record(root)
    folder = checked_path(root, "upstream", directory=True)
    metadata = checked_path(root, "upstream/.git", directory=True)
    if any(os.path.lexists(metadata / p) for p in ("commondir", "gitdir", "objects/info/alternates")):
        raise Blocked("mirror-redirection")

    def query(*args):
        return mirror_git(folder, *args).decode().rstrip("\n")

    if (query("rev-parse", "--show-toplevel") != str(folder)
            or query("rev-parse", "--absolute-git-dir") != str(metadata)
            or query("symbolic-ref", "HEAD") != "refs/heads/main"
            or query("rev-parse", "HEAD") != REVISION
            or query("remote", "get-url", "--all", "origin") not in (SOURCE, SOURCE + ".git")
            or query("status", "--porcelain=v1", "--ignored=matching", "--untracked-files=all")
            or read_bytes(root, "upstream/LICENSE") != read_bytes(root, "LICENSE")):
        raise Blocked("mirror-drift")


def restore_mirror(root=ROOT):
    verify_source_record(root)
    folder = checked_path(root, "upstream", directory=True, missing=True)
    if os.path.lexists(folder):
        raise Blocked("mirror-exists")
    # Reserve a new directory exclusively. An interrupted fetch never replaces earlier work.
    folder.mkdir(mode=0o755)
    mirror_git(folder, "init", "--quiet", "--template=", "--initial-branch=main")
    mirror_git(folder, "remote", "add", "origin", SOURCE + ".git")
    mirror_git(folder, "fetch", "--quiet", "--no-tags", "--no-recurse-submodules", "--depth=1",
               "origin", REVISION + ":refs/remotes/origin/main", timeout=120)
    if mirror_git(folder, "rev-parse", "refs/remotes/origin/main").strip() != REVISION.encode():
        raise Blocked("unexpected-revision")
    rows = mirror_git(folder, "ls-tree", "-r", "-z", REVISION).split(b"\0")
    if len(rows) != 417 or any(not row.startswith((b"100644 blob ", b"100755 blob ")) for row in rows[:-1]):
        raise Blocked("unexpected-mirror-tree")
    mirror_git(folder, "checkout", "--quiet", "--track", "-b", "main", "origin/main")
    verify_mirror(root)
    print("Restored main at " + REVISION + ". Run --check for the offline comparison.")


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def fetch_archive():
    opener = urllib.request.build_opener(NoRedirect)
    with opener.open(ARCHIVE, timeout=35) as response:
        blob = response.read(LIMIT + 1)
    if len(blob) > LIMIT:
        raise Blocked("archive-size")
    return blob


def unpack(blob):
    # Archive paths are never extracted. Only the four fixed inputs are materialized.
    inputs = {}
    expanded = 0
    with tarfile.open(fileobj=io.BytesIO(blob), mode="r|gz") as archive:
        for item in archive:
            path = PurePosixPath(item.name)
            if path.is_absolute() or ".." in path.parts or "\\" in item.name:
                raise Blocked("archive-path")
            expanded += item.size
            if expanded > 256 * 1024 * 1024:
                raise Blocked("archive-expanded")
            if len(path.parts) < 2:
                continue
            rel = "/".join(path.parts[1:])
            if rel not in SOURCE_FILES:
                continue
            if not item.isfile() or rel in inputs or item.size > 8 * 1024 * 1024:
                raise Blocked("archive-member")
            src = archive.extractfile(item)
            inputs[rel] = src.read()
            if len(inputs[rel]) != item.size:
                raise Blocked("archive-size")
    if set(inputs) != set(SOURCE_FILES):
        raise Blocked("archive-incomplete")
    return inputs


def validate(data, rules, root=ROOT):
    runner = checked_path(root, "scripts/validate.cjs")
    checked_path(root, "scripts/static/engine.js")
    proc = subprocess.run(["node", str(runner)], input=dumps({"data": data, "pack": rules}).encode(),
                          cwd=root, timeout=60, capture_output=True)
    if proc.returncode:
        raise Blocked("validator")
    return json.loads(proc.stdout)


def summarize(report):
    issues = report["issues"]
    print(f"tasks=43 languages=2 presets=4 fragments={report['fragments']} drift={len(issues)}")
    for issue in issues:
        values = (issue[key] for key in ("lang", "id", "preset", "code"))
        print("DRIFT", *(v if re.fullmatch(r"[a-zA-Z0-9.*_-]{1,48}", v) else "invalid" for v in values))
    if issues:
        print("Affected overlays disabled. Only the same native task and preset may be used.")
    return 2 if issues else 0


def store_candidate(inputs, root=ROOT):
    local = checked_path(root, ".local", directory=True)
    folder = checked_path(root, ".local/upstream-candidates", directory=True, missing=True)
    folder.mkdir(mode=0o700, exist_ok=True)
    name = digest("".join(digest(inputs[k]) for k in SOURCE_FILES).encode())
    rel = ".local/upstream-candidates/" + name
    dest = checked_path(root, rel, directory=True, missing=True)
    if dest.exists():
        if load_sources(root, rel) != inputs:
            raise Blocked("existing-candidate-conflict")
        return name
    with tempfile.TemporaryDirectory(dir=local) as tmp:
        bundle = Path(tmp) / "candidate"
        bundle.mkdir(mode=0o700)
        for fname in SOURCE_FILES:
            output = bundle / fname
            output.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
            with output.open("xb") as stream:
                stream.write(inputs[fname])
        if dest.exists() or dest.is_symlink():
            raise Blocked("destination-conflict")
        os.rename(bundle, dest)
    return name


def candidate_folder(key):
    if not key:
        return "upstream"
    if not re.fullmatch(r"[0-9a-f]{64}", key):
        raise Blocked("candidate-id")
    return ".local/upstream-candidates/" + key


def check_licenses(inputs, root=ROOT):
    for name in ("scripts/LICENSE", "custom_prompts/LICENSE"):
        if inputs["LICENSE"] != read_bytes(root, name):
            raise Blocked("license-drift")


def main():
    parser = argparse.ArgumentParser()
    operation = parser.add_mutually_exclusive_group(required=True)
    operation.add_argument("--check", action="store_true", help="Read offline inputs without changing any files.")
    operation.add_argument("--restore", action="store_true", help="Restore the fixed baseline into a new local mirror.")
    operation.add_argument("--pull", action="store_true", help="Fetch only public build inputs to a new local candidate.")
    parser.add_argument("--candidate", help="Check an isolated candidate by its printed identifier.")
    args = parser.parse_args()
    if args.candidate and not args.check:
        parser.error("Use --candidate only with --check.")
    try:
        if args.restore:
            restore_mirror()
            return 0
        inputs = unpack(fetch_archive()) if args.pull else load_sources(folder=candidate_folder(args.candidate))
        check_licenses(inputs)
        report = validate(parse_sources(inputs), load_rules())
        if args.pull:
            print("candidate=" + store_candidate(inputs))
        result = summarize(report)
        if args.check and not args.candidate:
            verify_mirror()
        return result
    except Blocked as exc:
        print("BLOCKED", str(exc), file=sys.stderr)
    except (OSError, ValueError, LookupError, TypeError, tarfile.TarError, subprocess.SubprocessError) as exc:
        print("BLOCKED upstream-input", type(exc).__name__, file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main())
