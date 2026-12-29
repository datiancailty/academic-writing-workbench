"""Offline, synthetic checks. No source file is admitted to the real manifest here."""
import sys
sys.dont_write_bytecode = True
from pathlib import Path

_here = Path(__file__).absolute().parent
if any(p.is_symlink() for p in [*reversed(_here.parents), _here, _here / "check_public_hygiene.py"]):
    sys.exit("BLOCKED script-link")

from contextlib import contextmanager, redirect_stderr, redirect_stdout
from unittest.mock import patch
from io import StringIO
import json
import os
import subprocess
import tempfile
from check_public_hygiene import ROOT, ROOT_FILES, WORKFLOW, check, digest, Blocked, findings, compact, read_bytes


def temp_root():
    # Cloud-sync providers can recreate empty fixture folders after cleanup.
    base = Path(tempfile.gettempdir()).resolve(strict=True)
    if base.is_relative_to(ROOT):
        raise Blocked("unsafe-test-temporary-directory")
    return tempfile.TemporaryDirectory(dir=base, prefix="paper-policy-")


@contextmanager
def isolated_index(root):
    # Exercise a disposable index. Do not attach Git operations to the real mirror.
    settings = {"GIT_DIR": str(root / ".git"), "GIT_WORK_TREE": str(root),
                "GIT_INDEX_FILE": str(root / ".git" / "index"),
                "GIT_OPTIONAL_LOCKS": "0", "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": os.devnull,
                "GIT_CONFIG_COUNT": "3", "GIT_CONFIG_KEY_0": "core.hooksPath",
                "GIT_CONFIG_VALUE_0": os.devnull, "GIT_CONFIG_KEY_1": "core.fsmonitor",
                "GIT_CONFIG_VALUE_1": "false", "GIT_CONFIG_KEY_2": "core.splitIndex",
                "GIT_CONFIG_VALUE_2": "false"}
    with patch.dict(os.environ, settings):
        subprocess.run(["git", "-C", str(root), "init", "--quiet", "--template=", "--initial-branch=main"],
                       stdin=subprocess.DEVNULL, capture_output=True, check=True)
        yield


def ignore_test():
    with temp_root() as folder, isolated_index(Path(folder)):
        root = Path(folder)
        (root / ".gitignore").write_bytes(read_bytes(ROOT, ".gitignore"))
        cmd = ["git", "-C", folder, "-c", "core.excludesFile=" + os.devnull]
        expected = ["/reports/", "/额外规则/", "/runs/", "/.local/", "/.local/", "/.venv/", "__pycache__/", "*.pyc", ".DS_Store"]
        paths = ["reports/a", "额外规则/a", "runs/a", ".local/a", ".local/engine-allowlist.json", ".venv/a",
                 "scripts/__pycache__/a", "web/one.pyc", "web/.DS_Store"]
        expected += ["/upstream/", "/releases/", ".env.*", "*.key", "*.pem", "/drafts/", "*.docx"]
        paths += ["upstream/README.md", "releases/archive", ".env.test", "key.key", "key.pem",
                  "drafts/a", "private.docx"]
        result = subprocess.run(cmd + ["check-ignore", "--no-index", "-v", "-z", "--stdin"],
                                input=("\0".join(paths) + "\0").encode(), capture_output=True, check=True)
        rows = result.stdout.decode().strip("\0").split("\0")
        assert rows[0::4] == [".gitignore"] * len(paths)
        assert rows[2::4] == expected and rows[3::4] == paths
        assert subprocess.run(cmd + ["check-ignore", "--no-index", "web/index.html"],
                              capture_output=True).returncode == 1
        print(f"ignore {len(paths)}/{len(paths)} public-control=OK")


def runtime_samples():
    """Invent a desktop package, never reference the machine running the test."""
    marker = "-".join(("desktop", "runtime"))
    product = ".fictional-writer"
    version = ".".join(map(str, (92, 8, 6)))
    parts = [product, marker, "example", version, "linux-x64", "node"]
    literal = "/".join(parts)
    separated = "Path.home() / " + " / ".join(json.dumps(p) for p in parts)
    hidden = "." + "-".join(("fictional", "web", "ui"))
    return [separated, literal, chr(92).join(parts), literal.replace("/", "%2F"),
            "os.path.join(base, " + ", ".join(repr(p) for p in parts) + ")",
            "path.join(base, " + json.dumps(marker.upper()) + ", 'tool')",
            "Path.home() / " + repr(hidden) + " / 'bin'",
            " / ".join(repr(p) for p in parts[-3:]), "/".join(parts[-3:]),
            literal.replace("-", "&#45;"), literal.replace("-", chr(92) + "u002d")]


def content_test():
    terms = (compact("synthetic-coral-ink"),)
    score = "A" + "I"
    samples = {
        "trace": ["D" + a + b for a in "RCMXNI" for b in ("", "01", "001")] +
                 ["D" + "M-A", "S" + "273", "§" + "06", "I" + ":1660", "源 " + "D", "源" + "S"],
        "local-path": ["/" + prefix + "/example" for prefix in
                       ("Users", "home", "Volumes", "private", "tmp", "mnt", "Library")] +
                      ["~" + "/x", "C" + ":" + chr(92) + "Users" + chr(92) + "a", "$" + "HOME/x", "com~apple" + "~CloudDocs",
                       "Mobile" + " Documents", "/" + "place/folder/example.md", chr(92)*2 + "host" + chr(92) + "share" + chr(92) + "draft", "file" + ":///x", "%2F" + "Users%2Fz"],
        "email": ["writer" + chr(64) + "example.invalid", "author" + "&#64;" + "example.invalid"],
        "secret": ["sk" + "-proj-" + "q" * 18, "gh" + "p_" + "1" * 32, "Bearer" + " " + "A" * 26,
                   "api" + "_key" + "=" + "s" * 21, "to" + "ken" + ": " + "z" * 30,
                   "pass" + "word" + "=" + "x" * 15, "-----BEGIN " + "PRIVATE KEY-----"],
        "score-bound": [score + suffix for suffix in ("GC < 5%", "压到 5%", "得分 ≤ 0.05",
                          " generated content below 5 percent", "生成率控制在百分之五")],
        "score-target": [score + s for s in (" 率 < 5%", "ＧＣ检测率低于５％", "率小于百分之五",
                         " score below 5 percent", "生成概率控制在 0.05", " 检测率 &lt; 5%")] +
                        ["保证通过" + score + "检测", ".".join(score) + "写作占比≤3%"],
        "restricted-term": ["Synthetic Coral Ink", "SYNTHETIC" + chr(0x200B) + "coral.ink"]
    }
    reverse = ["低于5%的" + score + "率", "控制在5%以内的" + score + "检测率",
               "<5% " + score + "率", "under 5% " + score + " score",
               "below 5% " + score + " detection", "≤ ５％ 的 " + score + "GC 生成率",
               "小于百分之五的" + score + "写作占比", "less than 5 percent " + score + " score",
               "&lt;5% " + score + "率", "under .05 " + score + " probability"]
    samples["score-bound"].extend(reverse)
    samples["score-target"].extend(["5%以内的" + score + "率", "5% or less for " + score + " detection",
                                    "５％以下的" + score + "GC 检测率", "5% " + score + " score"])
    samples["secret"].extend(["secret" + "_key" + '="..."', "APP_SECRET" + "_KEY" + "=abc",
                              '"secret' + '_key"' + ': "sample"', "secret" + "-key" + "='x'"])
    samples["trace"].extend(["S" + " 273", "S" + "\u00a0" + "273", "§" + "1", "§" + " 6",
                             "phase" + " 0 " + "report", "Phase" + "_0 " + "audit"])
    samples["local-path"].extend(["iCloud" + "/paper", "iCloud" + chr(92) + "draft"])
    samples["local-path"].extend(runtime_samples())
    samples["runtime-digest"] = [label + ' = "' + "ab" * 32 + '"' for label in
                                 ("BINARY_SHA", "CLI_SHA256", "ENGINE_BINARY_SHA256")]
    total = 0
    for kind, group in samples.items():
        for i, text in enumerate(group):
            assert kind in findings(text, terms), (kind, i)
            total += 1
    good = ["长度参考 95%–105%，不代替硬上限。", "AI 语言诊断未测，不能报告数值。",
            "约 ~2/3 的记录", "n = 12，SD = 1.2。只核对所给材料。", "6.3/general", "paper.md"]
    good.extend(["低于5%的误差来自舍入。", "控制在5%以内的样本误差。", "under 5% sampling error",
                 "below 5% error in the estimate", "正文控长 95%–105%。" + score + " 检测未测。",
                 "5% confidence interval for " + score + " training time", "S 27", "§7", "§10",
                 "phase 1 report", "iCloud", "secret" + "_key", "secret" + "_key" + '=""'])
    good.extend(["A desktop runtime is optional.", "runtime configuration", "engine version 92.8.6",
                 "Path.home() / 'manuscripts' / 'notes'", "assets/runtime-guide.html",
                 "baseline_sha = " + "a" * 64, "binary_sha = pending"])
    for index, text in enumerate(good):
        assert not findings(text, terms), ("clean", index)
    print(f"content blocked={total} clean={len(good)}")


def policy_test():
    with temp_root() as directory, isolated_index(Path(directory)):
        root = Path(directory)
        for name in (".local", "bridge", "scripts", "web", "custom_prompts", "reports", "upstream", "runs", "额外规则"):
            (root / name).mkdir()
        safe = b"Only a synthetic draft.\n"
        (root / ".github" / "workflows").mkdir(parents=True)
        paths = ("scripts/scan.py", "custom_prompts/p.json", "web/index.html", "bridge/server.py",
                 "web/LICENSE", *ROOT_FILES, WORKFLOW)
        for name in paths:
            (root / name).write_bytes(safe)
        (root / "启动论文工作台.command").chmod(0o755)
        private = root / ".local"
        vocab = private / "private-terms.txt"
        manifest = private / "public-files.json"
        reviewed = {"version": 1, "files": {name: digest(safe) for name in paths}}
        manifest.write_text(json.dumps(reviewed))
        blocked = 0
        allowed = 0

        def expect(reason="", **options):
            nonlocal blocked, allowed
            log = StringIO()
            try:
                with redirect_stderr(log), redirect_stdout(log):
                    check(root, **options)
            except Blocked:
                assert reason and reason in log.getvalue(), (reason, log.getvalue())
                assert "coral" not in log.getvalue() and str(root) not in log.getvalue()
                blocked += 1
            else:
                assert not reason, reason
                allowed += 1

        expect("required-terms")
        vocab.touch(mode=0o600)
        for data in (b"", b"  ", b"\xff", b"# example", b"Example\nexample", b"---", b"\0bad"):
            vocab.write_bytes(data)
            expect("required-terms")
        vocab.write_text("synthetic-coral-ink\n")
        expect()
        manifest.unlink()
        expect("required-manifest")
        manifest.write_text("{}")
        expect("required-manifest")
        manifest.write_text(json.dumps(reviewed))
        # Approved digests must never suppress content checks, including root files and the workflow.
        runtime_source = runtime_samples()[0].encode()
        for name in paths:
            target = root / name
            changed = {"version": 1, "files": {**reviewed["files"], name: digest(runtime_source)}}
            manifest.write_text(json.dumps(changed))
            target.write_bytes(runtime_source)
            expect("local-path")
            if name == "web/index.html":
                expect("local-path", products={name: runtime_source, "web/LICENSE": safe})
            target.write_bytes(safe)
        manifest.write_text(json.dumps(reviewed))
        sample = root / "scripts/scan.py"
        sample.write_bytes(safe + b"change")
        expect("unapproved")
        taint = b"Synthetic Coral Ink"
        sample.write_bytes(taint)
        bad_review = json.loads(json.dumps(reviewed))
        bad_review["files"][paths[0]] = digest(taint)
        manifest.write_text(json.dumps(bad_review))
        expect("restricted-term")
        sample.write_bytes(safe)
        manifest.write_text(json.dumps(reviewed))
        expect(products={"web/index.html": safe, "web/LICENSE": safe})
        expect("restricted-term", products={"web/index.html": taint, "web/LICENSE": safe})
        expect("missing", products={})
        added = root / "bridge/server.py"
        added.write_bytes(taint)
        expect("restricted-term")
        added.write_bytes(safe)
        vocab.chmod(0o644)
        expect("required-terms")
        vocab.chmod(0o600)
        rogue = root / "scripts/new.py"
        rogue.write_bytes(safe)
        expect("unapproved")
        rogue.unlink()
        for directory_name in ("reports", "upstream", ".local", "runs", "额外规则"):
            rogue.symlink_to(root / directory_name, target_is_directory=True)
            expect("unsafe-entry")
            rogue.unlink()
        relay = private / "relay"
        relay.symlink_to(root / "reports")
        for target in (relay, root / "missing", root.parent, root / "web/index.html"):
            rogue.symlink_to(target)
            expect("unsafe-entry")
            rogue.unlink()
        os.link(sample, rogue)
        expect("unsafe-entry")
        rogue.unlink()
        vocab.unlink()
        vocab.symlink_to(root / "web/index.html")
        expect("required-terms")
        vocab.unlink()
        vocab.touch(mode=0o600)
        vocab.write_text("synthetic-coral-ink\n")
        git = ["git", "-C", directory]
        subprocess.run(git + ["add", "-f", "--", *paths], check=True)
        expect(staged=True)
        for path in ("upstream/copy", "releases/copy", "unreviewed.txt", ".github/extra.yml"):
            item = root / path
            item.parent.mkdir(exist_ok=True)
            item.write_bytes(safe)
            subprocess.run(git + ["add", "-f", "--", path], check=True)
            expect("index", staged=True)
            subprocess.run(git + ["rm", "--cached", "--quiet", "--", path], check=True)
            item.unlink()
        subprocess.run(git + ["update-index", "--chmod=-x", "启动论文工作台.command"], check=True)
        expect("index", staged=True)
        subprocess.run(git + ["update-index", "--chmod=+x", "启动论文工作台.command"], check=True)
        expect(staged=True)
        # The private pin is ignored even though it is valid JSON, and force-staging must fail.
        pin = private / "engine-allowlist.json"
        pin.write_bytes(b"{}")
        subprocess.run(git + ["add", "-f", "--", str(pin.relative_to(root))], check=True)
        expect("index", staged=True)
        subprocess.run(git + ["rm", "--cached", "--quiet", "--", str(pin.relative_to(root))], check=True)
        added.write_bytes(runtime_source)
        subprocess.run(git + ["add", "-f", "--", "bridge/server.py"], check=True)
        changed = {"version": 1, "files": {**reviewed["files"], "bridge/server.py": digest(runtime_source)}}
        manifest.write_text(json.dumps(changed))
        added.write_bytes(safe)
        expect("local-path", staged=True)
        manifest.write_text(json.dumps(reviewed))
        subprocess.run(git + ["add", "-f", "--", "bridge/server.py"], check=True)
        expect(staged=True)
        sample.write_bytes(taint)
        subprocess.run(git + ["add", "-f", "--", paths[0]], check=True)
        sample.write_bytes(safe)
        expect("restricted-term", staged=True)
        subprocess.run(git + ["add", "-f", "--", paths[0]], check=True)
        (root / "runs" / "synthetic").write_bytes(safe)
        subprocess.run(git + ["add", "-f", "--", "runs/synthetic"], check=True)
        expect("index", staged=True)
        print(f"policy blocked={blocked} clean={allowed} staged-isolation=OK")


if __name__ == "__main__":
    ignore_test()
    content_test()
    policy_test()
