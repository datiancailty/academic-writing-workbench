"""Fail closed on private content. Never include matches or paths in a diagnostic."""
from functools import lru_cache
import os
from pathlib import Path
import re
import stat
import tempfile

from scripts import check_public_hygiene as hygiene

ROOT = Path(__file__).absolute().parents[1]
ACCOUNT = re.compile(
    r"(?i)(?<![\w])(?:user(?:name|_id)?|login|account(?:_id)?|e-mail|email|phone|"
    r"账号|帐号|用户名|账户|手机号|电话|邮箱|身份证号|联络方式|作者姓名|通讯作者)"
    r"""[\s"']{0,8}[:=：]\s*["']?[^\s"'{}<>,;，。]{1,}"""
    r"|(?<![a-z0-9])(?:\+?86[- ]?)?1[3-9]\d{9}(?![a-z0-9])|(?<![a-z0-9])\d{17}[0-9x](?![a-z0-9])"
    r"|(?<![\w])(?:wb2\.[a-z0-9_-]{20,}|(?:x-bridge-|refresh[_ -]?|session[_ -]?|access[_ -]?)"
    r"""(?:token|key)["']?\s*[:=]\s*["']?[^\s"'{}<>,;]+)"""
    r"|(?:密钥|密码|口令|令牌|凭据|验证码|密码串|密码为|账号为|帐号为)\s*[:=：为]\s*\S+"
    r"|(?<![a-z])[a-z]{2,24}://[^\s/]+:[^\s/]+@"
)
ASSIGNMENT = re.compile(
    r"""(?i)(?<![a-z0-9])(?:api[-_ ]?key|token|secret(?:[-_]key)?|password|passwd|credential|"""
    r"""authorization|user(?:name|_id)?|account|access[-_ ]?key|session[-_ ]?id)["']?\s*[:=：]\s*["']?[^\s'"{}<>,;]+"""
    r"|(?:sk[-_]|gh[pousr]_|github_pat_)[\w-]{8,}|wb2\.[a-zA-Z0-9_-]{20,}"
)
# Ignore editorial and provenance warnings here. The publishing boundary scans all categories.
PRIVATE_KEY = re.compile(r"(?i)(?:account|username|email|phone|password|passwd|credential|secret|token|"
                         r"auth(?:orization)?|api[-_ ]?key|账号|帐号|口令|密码|令牌|手机|邮箱)$")


def scratch_parent():
    """Use an OS temporary directory, never an ambient project-relative working directory."""
    path = Path(tempfile.gettempdir()).resolve(strict=True)
    info = path.stat()
    if path.is_relative_to(ROOT) or not stat.S_ISDIR(info.st_mode):
        raise OSError("unsafe temporary parent")
    if info.st_uid != os.getuid() and not (info.st_uid == 0 and info.st_mode & stat.S_ISVTX):
        raise OSError("untrusted temporary parent")
    return path


@lru_cache(maxsize=4)
def _policy(version):
    terms, _, errors = hygiene.load_policy(ROOT)
    if "required-terms" in errors or not terms:
        raise ValueError("privacy_policy")
    return terms


def _terms():
    source = hygiene.checked_path(ROOT, hygiene.TERMS)
    info = source.lstat()
    if info.st_uid != os.getuid() or stat.S_IMODE(info.st_mode) != 0o600:
        raise ValueError("privacy_policy")
    return _policy((info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns))


def is_sensitive(text):
    if not isinstance(text, str):
        return True
    try:
        terms = _terms()
        for _ in range(3):
            cleaned = hygiene.norm(text)
            if ("\0" in cleaned or any(0xD800 <= ord(c) <= 0xDFFF for c in cleaned)
                    or any(hygiene.PATTERNS[k].search(cleaned) for k in ("email", "secret", "local-path"))
                    or ACCOUNT.search(cleaned) or ASSIGNMENT.search(cleaned)):
                return True
            folded = hygiene.compact(cleaned)
            if any(term in folded for term in terms):
                return True
            decoded = hygiene.unescape(text)
            if decoded == text:
                break
            text = decoded
    except (ValueError, OSError, UnicodeError, RecursionError):
        return True
    return False


def unsafe_data(value):
    """Inspect structured values individually, including arbitrary ledger keys."""
    if isinstance(value, dict):
        return any(PRIVATE_KEY.search(k) or is_sensitive(k) or unsafe_data(v) for k, v in value.items())
    if isinstance(value, (list, tuple)):
        return any(unsafe_data(v) for v in value)
    return isinstance(value, str) and is_sensitive(value)
