"""Manuscript-only scopes. Character offsets count Unicode code points, not UTF-16 units."""
from difflib import SequenceMatcher
from hashlib import sha256
import json
import re

from .gates import TASKS, valid_text, validate_facts
from .privacy import ROOT, unsafe_data, is_sensitive
from scripts.check_public_hygiene import read_bytes, load_policy

BASELINE = "623141028eecee5277430339068b677cd466b808"
FEATURES = {"W1", "W2", "W3", "W4"}
HEADERS = {"snapshot", "prompt", "engine", "settings", "facts"}
SNAPSHOT = {"source", "slot", "task", "start", "end", "version"}
SETTINGS = {"lang", "mode", "preset", "variant", "switches", "extra"}
HIGHLIGHT = re.compile(
    r"\[\s*\d+(?:\s*[,，−–—-]\s*\d+)*\s*\]|[+±−-]?\d+(?:[.]\d+)?(?:[%％‰])?"
    r"|(?:至少|至多|不足|不超过|大于|小于|高于|低于|不低于|不高于|可能|应当|必须|未必|无|仅|不|未|否|若|显著)"
    r"|(?:[<>≤≥!=≈≠]=?)|\b(?:may|might|can|must|should|never|not|only|unless|at least|at most)\b", re.I)
TOKENIZER = re.compile(HIGHLIGHT.pattern + r"|[A-Za-z]+(?:'[A-Za-z]+)?|\s+|.", re.I | re.S)


def digest(text):
    return sha256(text.encode()).hexdigest()


def baseline():
    ref = read_bytes(ROOT, "upstream/.git/HEAD").decode().strip()
    if ref == "ref: refs/heads/main":
        ref = read_bytes(ROOT, "upstream/.git/refs/heads/main").decode().strip()
    if ref != BASELINE:
        raise ValueError("baseline_changed")
    _, manifest, errors = load_policy(ROOT)
    if errors:
        raise ValueError("policy")
    keys = sorted(name for name in manifest if name.startswith("custom_prompts/"))
    if not keys:
        raise ValueError("overlay")
    for name in keys:
        if sha256(read_bytes(ROOT, name)).hexdigest() != manifest[name]:
            raise ValueError("overlay_changed")
    return ref, "overlay-" + digest("\n".join(name + ":" + manifest[name] for name in keys))[:16]


def scope(snapshot):
    return snapshot["source"][snapshot["start"]:snapshot["end"]]


def validate(data):
    if not isinstance(data, dict) or set(data) != HEADERS or data["engine"] not in ("codex", "gemini"):
        raise ValueError("run_fields")
    shot = data["snapshot"]
    st = data["settings"]
    if not isinstance(shot, dict) or set(shot) != SNAPSHOT or not isinstance(st, dict) or set(st) != SETTINGS:
        raise ValueError("run_shape")
    task = shot["task"]
    if not isinstance(task, str) or task not in TASKS or not valid_text(shot["source"]):
        raise ValueError("source")
    addition = task.startswith("ADD-")
    slot = shot["slot"]
    if (not isinstance(slot, str) or not re.fullmatch(r"a[01]" if addition else r"(?:raw|f[0-9]{1,2})", slot)
            or task == "ADD-B" and slot != "a0"):
        raise ValueError("slot")
    permitted = json.loads(read_bytes(ROOT, "custom_prompts/overlays/review-slots.json"))[task]
    if slot != "raw" and slot not in permitted:
        raise ValueError("not_manuscript")
    if (any(type(shot[k]) is not int for k in ("start", "end")) or
            not 0 <= shot["start"] < shot["end"] <= len(shot["source"]) or not scope(shot).strip()):
        raise ValueError("range")
    if (not isinstance(shot["version"], str) or not re.fullmatch(r"[0-9]{1,12}:[0-9a-f]{64}", shot["version"])
            or shot["version"].split(":")[1] != digest(shot["source"])):
        raise ValueError("version")
    if not valid_text(data["prompt"], 250000) or scope(shot).strip() not in data["prompt"]:
        raise ValueError("prompt")
    if (st["lang"] not in ("zh", "en") or st["mode"] not in ("native", "fusion") or
            st["preset"] not in ("general", "journal", "thesis", "review") or type(st["extra"]) is not bool
            or not isinstance(st["switches"], dict) or set(st["switches"]) != FEATURES
            or any(type(v) is not bool for v in st["switches"].values())):
        raise ValueError("settings")
    spec = {} if addition else json.loads(read_bytes(
        ROOT, f"custom_prompts/overlays/chapter-{int(task.split('.')[0]):02}.json"))[task]
    modes = spec.get("modes", []) if st["mode"] == "fusion" else []
    enabled = set(spec.get("options", {})) if st["mode"] == "fusion" else set()
    if ((st["variant"] not in (modes or [None])) or
            any(on and code not in enabled for code, on in st["switches"].items())
            or addition and (st["mode"] != "fusion" or st["extra"])):
        raise ValueError("task_options")
    validate_facts(task, data["facts"])


def sensitive(data):
    return unsafe_data(data) or is_sensitive(json.dumps(data, ensure_ascii=False))


def diff(before, after):
    """Bound worst-case comparison work. Long replacements keep exact text and salient spans."""
    old, new = TOKENIZER.findall(before), TOKENIZER.findall(after)
    left = 0
    while left < min(len(old), len(new)) and old[left] == new[left]:
        left += 1
    a, b = len(old), len(new)
    while a > left and b > left and old[a - 1] == new[b - 1]:
        a -= 1
        b -= 1
    operations = []

    def put(kind, x, y):
        if not x and not y:
            return
        operations.append({"op": kind, "before": x, "after": y,
                           "important": kind != "equal" and bool(HIGHLIGHT.search(x) or HIGHLIGHT.search(y))})

    common = "".join(old[:left])
    put("equal", common, common)
    if (a - left) * (b - left) > 6_000_000:
        put("replace", "".join(old[left:a]), "".join(new[left:b]))
    else:
        matcher = SequenceMatcher(None, old[left:a], new[left:b], autojunk=False)
        for op, i, j, k, m in matcher.get_opcodes():
            put(op, "".join(old[left+i:left+j]), "".join(new[left+k:left+m]))
    common = "".join(old[a:])
    put("equal", common, common)
    return operations
