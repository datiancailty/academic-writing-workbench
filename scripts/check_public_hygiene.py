"""Inspect every public byte, including this module, before build and commit."""
import argparse
from hashlib import sha256
import html
import json
import os
from pathlib import Path, PurePosixPath
import re
import stat
import subprocess
import sys
import unicodedata
from urllib.parse import unquote

ROOT = Path(__file__).absolute().parents[1]
TREES = ("bridge", "scripts", "custom_prompts", "web")
ROOT_FILES = (".gitignore", "README.md", "LICENSE", "UPSTREAM_SOURCE.json", "启动论文工作台.command")
WORKFLOW = ".github/workflows/pages.yml"
EXECUTABLES = {"启动论文工作台.command", "scripts/hooks/pre-commit"}
TERMS = ".local/private-terms.txt"
MANIFEST = ".local/public-files.json"


class Blocked(ValueError):
    pass


def checked_path(root, rel, *, directory=False, missing=False):
    """Reject links before resolution. Even a link back into the tree is ambiguous."""
    root = Path(root).absolute()
    if ".." in root.parts:
        raise Blocked("root")
    components = PurePosixPath(rel)
    if not components.parts or components.is_absolute() or ".." in components.parts or "\\" in str(rel):
        raise Blocked("path")
    path = root / components
    if str(components) != str(rel):
        raise Blocked("path")
    for parent in reversed(path.parents):
        if not stat.S_ISDIR(parent.lstat().st_mode):
            raise Blocked("link-or-parent")
    try:
        meta = path.lstat()
    except FileNotFoundError:
        if missing:
            return path
        raise
    if stat.S_ISLNK(meta.st_mode):
        raise Blocked("link")
    if path.resolve(strict=True) != path or not path.is_relative_to(root):
        raise Blocked("realpath")
    if directory:
        if not stat.S_ISDIR(meta.st_mode):
            raise Blocked("directory")
    elif not stat.S_ISREG(meta.st_mode) or meta.st_nlink != 1:
        raise Blocked("nonregular")
    return path


def read_bytes(root, rel):
    path = checked_path(root, rel)
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as stream:
        info = os.fstat(stream.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
            raise Blocked("nonregular")
        return stream.read()


def digest(data):
    return sha256(data).hexdigest()


def norm(text):
    return "".join(c for c in unicodedata.normalize("NFKC", text)
                   if unicodedata.category(c) != "Cf").casefold()


def compact(text):
    return re.sub(r"[\s._·/—-]+", "", norm(text))


def unique_pairs(pairs):
    values = {}
    for key, value in pairs:
        if key in values:
            raise Blocked("duplicate-config-key")
        values[key] = value
    return values


def public_path(key):
    if key in ROOT_FILES or key == WORKFLOW:
        return True
    name = PurePosixPath(key)
    if (str(name) != key or len(name.parts) < 2 or name.parts[0] not in TREES or "\\" in key
            or not key.isprintable() or any(part.casefold() in {
                "..", ".git", ".local", ".venv", "runs", "reports", "releases", "upstream",
                "额外规则", "__pycache__", ".ds_store", "private-terms.txt", "engine-allowlist.json",
                "public-files.json", "auth.json"} or part.casefold().startswith(".env")
                for part in name.parts) or key.casefold().endswith((".pyc", ".pyo", ".key", ".pem", ".p12"))):
        return False
    return name.parts[0] != "web" or key in ("web/index.html", "web/LICENSE")


def load_policy(root):
    issues = []
    terms = ()
    approved = {}
    try:
        info = checked_path(root, TERMS).lstat()
        if info.st_uid != os.getuid() or stat.S_IMODE(info.st_mode) != 0o600:
            raise Blocked("private-policy-permissions")
        lines = read_bytes(root, TERMS).decode("utf-8-sig").splitlines()
        cleaned = [compact(line.strip()) for line in lines]
        if (not cleaned or any(len(word) < 2 or len(word) > 200 or not any(ch.isalpha() for ch in word)
                               for word in cleaned)
                or any(line.lstrip().startswith("#") or not line.isprintable() for line in lines)
                or len(set(cleaned)) != len(cleaned)):
            raise Blocked("terms")
        terms = tuple(cleaned)
    except (OSError, ValueError, UnicodeError):
        issues.append("required-terms")
    try:
        doc = json.loads(read_bytes(root, MANIFEST).decode("utf-8"), object_pairs_hook=unique_pairs)
        if (not isinstance(doc, dict) or set(doc) != {"version", "files"} or doc["version"] != 1
                or not isinstance(doc["files"], dict) or not doc["files"]):
            raise Blocked("manifest")
        for key, value in doc["files"].items():
            if not public_path(key) or not isinstance(value, str) or not re.fullmatch("[a-f0-9]{64}", value):
                raise Blocked("manifest")
        if not {*ROOT_FILES, WORKFLOW}.issubset(doc["files"]):
            raise Blocked("incomplete-scope")
        approved = doc["files"]
    except (OSError, ValueError, UnicodeError):
        issues.append("required-manifest")
    return terms, approved, issues


def patterns():
    # In a reversed claim, only a short grammatical connector may separate the
    # bound from the score. A nearby length or measurement is not a score.
    reverse_metric = (
        r"(?:a[\s._-]*i(?:[\s._-]*g[\s._-]*c)?|人工智能|机器(?:写作|生成))[\s._-]*"
        r"(?:(?:疑似|文本|内容|写作|生成|综合|查重|generated|writing|content)[\s._-]*){0,3}"
        r"(?:率|占比|比例|检测|得分|分值|指数|分数|概率|含量|痕迹|score|detect(?:ion|or)?|rate|probability|likelihood)"
    )
    amount = r"(?:\d+(?:[.]\d+)?\s*(?:%|per\s*cent\b|分)|百分之[零〇一二三四五六七八九十百点\d.]+)"
    connector = (r"\s*(?:以内|以下|之内|之下|或更低|or\s+(?:less|lower|below)|max(?:imum)?)?"
                 r"\s*(?:的|for\s+(?:the\s+)?|on\s+(?:the\s+)?|of\s+)?\s*")
    comparison = (r"(?:<=?|≤|=|低于|小于|不高于|不超过|至多|控制[在到]|压[到至]|[降减][至到]|少于|"
                  r"\b(?:under|below|less\s+than|at\s+most|no\s+more\s+than|up\s+to)\b)\s*")
    reverse_bound = comparison + r"(?:" + amount + r"|(?:\d+(?:[.]\d+)?|[.]\d+))" + connector + reverse_metric
    reverse_target = amount + connector + reverse_metric
    # A path can be expressed as separate quoted components (pathlib, joined arrays
    # or another path builder). Detect the component context without a machine name.
    runtime_dir = r"(?:desktop[-_.]runtime|[.][a-z0-9][a-z0-9_-]{0,48}[-_.]web[-_.]ui)"
    separator = r"""(?:[/\\]|["'\x60]\s*[/,+]\s*["'\x60])"""
    platform = r"(?:mac(?:os)?|darwin|linux|win(?:32)?)[-_.](?:arm64|aarch64|x64|x86_64)"
    runtime_path = (
        r"""(?:[/\\]|[/+(,]\s*["'\x60])""" + runtime_dir + r"""(?=[/\\'"\x60]|$)|"""
        r"(?<![a-z0-9_-])" + runtime_dir + separator + r"|"
        r"(?<![a-z0-9])v?\d{1,4}(?:\.\d{1,4}){1,3}" + separator + platform + separator +
        r"(?:node|python(?:3(?:\.\d+)?)?|bin)(?![a-z0-9_-])"
    )
    return {
        "trace": r"(?<![a-z0-9])(?:d(?:r|c|m|x|n|i)(?:[-_ ]?(?:[0-9]{1,4}|[abc](?![a-z])))?|[sd]\s*\d{3,4})(?![a-z0-9])|"
                 r"§\s*0?[1-6](?!\d)|(?<![a-z])i\s*[:：]\s*16[6]0(?!\d)|"
                 r"源\s*[ds](?![a-z])|\bsource\s+[ds](?![a-z])|(?:阶段|phase)[\s_-]*0[\s_-]+(?:report|audit|summary)\b",
        "runtime-digest": r"""\b(?:(?:codex|gemini|cli|engine|runtime|executable|binary)[_-]){1,3}"""
                          r"""sha(?:_?256)?["']?\s*[:=]\s*["']?[0-9a-f]{64}(?![0-9a-f])""",
        "local-path": runtime_path + r"|" + r"(?:^|[\s'\"(])/(?!/)(?:[a-z_\u4e00-\u9fff][\w.+~-]*/)+[\w.+~-]+|"
                      r"(?<![a-z0-9])\\\\[a-z0-9._-]+\\[a-z0-9._-]+\\|"
                      r"(?:fil[e]:/+|(?<![a-z0-9])(?:[a-z]:[\\/]|~(?:[a-z_][a-z0-9_.-]*)?[/\\])|"
                      r"(?:\$\{?home\}?|%userprofile%|%homedrive%|\$\{?userprofile\}?)[/\\]|"
                      r"[/\\](?:users|home|root|private|volumes|mnt|media|library|desktop|documents|downloads|"
                      r"tmp|var|opt|etc|storage|workspace|data|srv|run|cores|system|applications|usr/local)[/\\]|"
                      r"mobile\s+documents|com[~.]apple[~.]clouddocs|iclo[u]d\s*drive|"
                      r"(?:icloud|onedrive|dropbox|google\s*drive|百度网盘|阿里云盘|坚果云|云盘)[/\\])",
        "email": r"[\w.!#$%&'*+/=?^_`{|}~-]{1,128}@[\w-]+(?:\.[\w-]+)+",
        "secret": r"\b(?:sk[-_](?:proj[-_])?[\w-]{8,}|gh[pousr]_[\w-]{10,}|github_pat_[\w-]{10,}|"
                  r"(?:akia|asia)[a-z0-9]{16}|aiza[\w-]{25,}|xox[baprs]-[\w-]{8,}|"
                  r"eyj[\w-]{6,}\.[\w-]{5,}\.[\w-]{5,})\b|"
                  r"-----begin (?:[a-z0-9 ]+ )?private key-----|\bbearer\s+[-a-z0-9._~+/]{5,}|"
                  r"(?:\b(?:[a-z0-9]+[_-])*(?:api[_ -]?key|access[_ -]?key|secret|password|passwd|"
                  r"token|authorization|credential|client[_-]?secret)|密钥|口令|令牌)[\"']?\s*[:=]\s*[\"']?[^\s'\"{}<>,;]{4,}|"
                  r"\b(?:[a-z0-9]+[_-])*secret[_ -]?key[\"']?\s*[:=]\s*"
                  r"(?:\"[^\"\r\n]+\"|'[^'\r\n]+'|[^\s'\"{}<>,;]+)|"
                  r"https?://[^/\s:@]+:[^/\s@]+@",
        "score-bound": r"(?:a[\s._-]*i(?:[\s._-]*g[\s._-]*c)?|人工智能|机器生成)"
                       r"(?:疑似|写作|生成|文本|检测|总|比例|得分|分值|内容|查重|指数|含量|占比|率|值|结果|分数|检测器|score|risk|content|check|detector|generated|[ :_-]){0,22}"
                       r"(?:[<≤=]|低于|小于|压到|不超(?:过)?|控制(?:到|在)|降到|降至|减至|少于|below|under|less than|at most)"
                       r"\s*(?:[0-9.]+\s*(?:%|percent)?|百分之[零一二三四五六七八九十百0-9]+)|"
                       r"(?:零|0\s*%)\s*(?:a[. _-]*i(?:gc)?|人工智能)\s*(?:率|检测|痕迹|生成|score)|" + reverse_bound,
        "score-target": r"(?:a[\s._-]*i(?:[\s._-]*g[\s._-]*c)?|人工智能|机器(?:写作|生成)|生成式检测|疑似生成)"
                        r"[^。！？\n{}]{0,24}?(?:率|占比|比例|度|值|分数|检测|概率|痕迹|含量|score|detect(?:or|ion)?|generated|likelihood|probability|rate)"
                        r"[^。！？\n{}]{0,18}?(?:\d+(?:[.]\d+)?\s*(?:%|percent|分)|百分之[零一二三四五六七八九十百\d]+|"
                        r"(?:低于|降至|控制在|至多|不高于|[<≤]|below|under|at most)\s*[\d.]+|"
                        r"(?:归零|清零|保证通过|包过|必过|零风险))|"
                        r"(?:包过|保证通过|确保通过|绕过|规避|guarantee\w*|bypass)\s*(?:全部|所有|any |all )?(?:a\s*i|人工智能)(?:gc)?\s*(?:检测|查重|detect)|" + reverse_target,
    }


PATTERNS = {kind: re.compile(expr, re.I) for kind, expr in patterns().items()}


def unescape(text):
    def codepoint(match):
        return chr(int(match.group(1) or match.group(2), 16))
    return re.sub(r"\\(?:u([0-9a-fA-F]{4})|x([0-9a-fA-F]{2}))", codepoint, html.unescape(unquote(text)))


def findings(text, terms):
    hits = {}
    for _ in range(3):
        cleaned = norm(text)
        if chr(0) in cleaned or any(0xD800 <= ord(ch) <= 0xDFFF for ch in cleaned):
            hits["encoding"] = 0
        for tag, pattern in PATTERNS.items():
            match = pattern.search(cleaned)
            if match:
                hits.setdefault(tag, cleaned.count("\n", 0, match.start()) + 1)
        folded = compact(cleaned)
        if any(word in folded for word in terms):
            hits["restricted-term"] = 0
        decoded = unescape(text)
        if decoded == text:
            break
        text = decoded
    return hits


def tree_files(root, rel, issues):
    try:
        folder = checked_path(root, rel, directory=True)
        entries = sorted(os.scandir(folder), key=lambda entry: entry.name)
    except (OSError, Blocked):
        issues.append("unsafe-tree:" + digest(rel.encode())[:10])
        return
    for entry in entries:
        name = rel + "/" + entry.name
        try:
            if entry.is_dir(follow_symlinks=False):
                yield from tree_files(root, name, issues)
            else:
                yield name, read_bytes(root, name)
        except (OSError, Blocked):
            issues.append("unsafe-entry:" + digest(os.fsencode(name))[:10])


def index_files(root):
    def git(*args):
        return subprocess.run(["git", "-C", str(root), *args], stdout=subprocess.PIPE,
                              stderr=subprocess.PIPE, check=True).stdout
    if Path(os.fsdecode(git("rev-parse", "--show-toplevel").rstrip(b"\n"))) != root:
        raise Blocked("wrong-repository")
    restricted = ("runs", ".local", "reports", "额外规则", "upstream", ".venv", "releases")
    if git("ls-files", "-z", "--", *restricted):
        raise Blocked("private-index-entry")
    for row in git("ls-files", "--stage", "-z").split(b"\0"):
        if not row:
            continue
        meta, name = row.split(b"\t", 1)
        mode, oid, stage = meta.split()
        if mode not in (b"100644", b"100755") or stage != b"0":
            raise Blocked("unsafe-index-entry")
        path = name.decode("utf-8")
        if not public_path(path) or (mode == b"100755") != (path in EXECUTABLES):
            raise Blocked("unexpected-index-entry")
        yield path, git("cat-file", "blob", oid.decode("ascii"))


def check(root, *, products=None, staged=False, require_web=False):
    root = Path(root).absolute()
    terms, approved, issues = load_policy(root)
    seen = set()
    scanned = 0

    def inspect(name, data):
        nonlocal scanned
        scanned += 1
        tag = digest(os.fsencode(name))[:10]
        if not public_path(name):
            issues.append("unexpected:" + tag)
        if name in seen:
            issues.append("duplicate:" + tag)
        seen.add(name)
        if digest(data) != approved.get(name):
            issues.append("unapproved:" + tag)
        try:
            content = data.decode("utf-8")
            for hit, line in findings(name + "\n" + content, terms).items():
                issues.append(f"{hit}:{tag}:{max(0, line-1)}")
        except UnicodeError:
            issues.append("encoding:" + tag)

    if staged:
        try:
            for name, data in index_files(root):
                inspect(name, data)
        except (OSError, ValueError, subprocess.CalledProcessError):
            issues.append("index")
    else:
        for name in ROOT_FILES:
            try:
                inspect(name, read_bytes(root, name))
            except (OSError, Blocked):
                issues.append("unsafe-entry:" + digest(name.encode())[:10])
        for tree in (*TREES, ".github"):
            if tree == "web" and products is not None:
                for name, data in products.items():
                    if PurePosixPath(name).parts[:1] != ("web",) or ".." in PurePosixPath(name).parts:
                        issues.append("product-path")
                    inspect(name, data)
                continue
            if tree == "web" and not require_web and not os.path.lexists(root / tree):
                continue
            for name, data in tree_files(root, tree, issues):
                inspect(name, data)
    for name in approved.keys() - seen:
        if (not name.startswith("web/") or require_web or products is not None or staged
                or os.path.lexists(root / "web")):
            issues.append("missing:" + digest(name.encode())[:10])
    if not scanned:
        issues.append("empty-tree")
    if issues:
        print(f"BLOCKED files={scanned} findings={len(issues)} " + " ".join(issues[:12]), file=sys.stderr)
        raise Blocked("hygiene")
    print(f"OK files={scanned} findings=0")
    return scanned


def initialize_manifest(root):
    """Bootstrap a fresh, explicitly reviewed clone. Never refresh a local approval."""
    directory = checked_path(root, ".local", directory=True).stat()
    path = checked_path(root, MANIFEST, missing=True)
    if (os.path.lexists(path) or directory.st_uid != os.getuid()
            or stat.S_IMODE(directory.st_mode) != 0o700):
        raise Blocked("private-directory-or-existing-manifest")
    terms, _, issues = load_policy(root)
    if issues != ["required-manifest"] or not terms:
        raise Blocked("private-policy-required")
    result = subprocess.run(["git", "-C", str(root), "diff-index", "--quiet", "--cached", "HEAD", "--"],
                            capture_output=True)
    if result.returncode:
        raise Blocked("not-a-clean-commit")
    files = {}
    for name, data in index_files(root):
        if (name in files or read_bytes(root, name) != data
                or findings(name + "\n" + data.decode("utf-8"), terms)):
            raise Blocked("unreviewed-index")
        files[name] = digest(data)
    if not {*ROOT_FILES, WORKFLOW, "web/index.html", "web/LICENSE"}.issubset(files):
        raise Blocked("incomplete-scope")
    observed = set(ROOT_FILES)
    for tree in (*TREES, ".github"):
        for name, data in tree_files(root, tree, issues):
            if digest(data) != files.get(name):
                raise Blocked("unreviewed-tree")
            observed.add(name)
    if issues != ["required-manifest"] or observed != files.keys():
        raise Blocked("unreviewed-tree")
    data = json.dumps({"version": 1, "files": files}, ensure_ascii=False, indent=2, sort_keys=True) + "\n"
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, "wb") as stream:
        stream.write(data.encode())


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--staged", action="store_true", help="Also require a clean, reviewed Git index.")
    parser.add_argument("--init-from-head", action="store_true",
                        help="Create a missing private manifest from a reviewed, clean Git checkout.")
    args = parser.parse_args()
    try:
        if args.init_from_head:
            initialize_manifest(ROOT)
        check(ROOT, require_web=True)
        if args.staged:
            check(ROOT, staged=True, require_web=True)
    except (Blocked, OSError, UnicodeError, subprocess.CalledProcessError):
        if args.init_from_head:
            print("BLOCKED local-setup: check private policy, existing manifest and reviewed checkout.",
                  file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
