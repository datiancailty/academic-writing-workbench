"""Independent local checks. A failed layer can never be waived by its peer."""
from ..privacy import unsafe_data

TASKS = {f"{i}.{j}" for i, n in enumerate((2, 3, 5, 3, 8, 7, 5, 4, 3, 3), 1)
         for j in range(1, n + 1)} | {"ADD-B", "ADD-C"}
BOOL_FIELDS = {"prover_verified", "doctor", "numbers", "no_new_experiments",
               "partial_scope", "unconfirmed_declarations", "literature_review"}
LIST_FIELDS = {"terms", "allowed_ids"}
TEXT_FIELDS = {"paradigm", "time_state", "section"}
LEDGERS = {"claim_ledger", "lit_ledger"}
MAX_TEXT = 64000
MAX_OUTPUT = 96000


def valid_text(text, limit=MAX_TEXT):
    return isinstance(text, str) and 0 < len(text) <= limit and bool(text.strip()) and chr(0) not in text


def first_layer_facts(facts):
    first = {k: v for k, v in facts.items() if k not in ("terms", "literature_review")}
    if first.get("doctor") is True:
        first["doctor"] = "diagnose"
    return first


def validate_facts(task, facts):
    if not isinstance(task, str) or task not in TASKS or not isinstance(facts, dict):
        raise ValueError("invalid_task")
    for k, v in facts.items():
        if k in BOOL_FIELDS and type(v) is bool:
            continue
        if k in TEXT_FIELDS and valid_text(v, 80) and v.isprintable() and "/" not in v and chr(92) not in v:
            continue
        if k in LIST_FIELDS and isinstance(v, list) and len(v) <= 100 and all(
                valid_text(x, 40 if k == "terms" else 80) for x in v):
            continue
        if k in LEDGERS and isinstance(v, (list, dict)):
            continue
        raise ValueError("invalid_facts")
    from . import upstream_gate
    upstream_gate.validate_facts(task, first_layer_facts(facts))


def unavailable(reason="尚未运行，不能据此回填。"):
    return {"status": "BLOCKED", "ran": False, "findings": [
        {"severity": "block", "code": "not_run", "message": reason}]}


def pending():
    return {"status": "BLOCKED", "upstream": unavailable(), "personal": unavailable()}


def _layer(module, task, source, candidate, facts):
    try:
        result = module.check(task, source, candidate, facts)
        status = result["status"]
        rows = result["findings"]
        if status not in ("PASS", "WARN", "BLOCKED") or not isinstance(rows, list):
            raise ValueError
        if any(row.get("severity") not in ("block", "warn", "manual") or
               not isinstance(row.get("message"), str) or not isinstance(row.get("code"), str)
               for row in rows):
            raise ValueError
        if unsafe_data(result):
            return unavailable("检查结果含敏感信息，已阻断展示与保存。")
        if any(row["severity"] == "block" for row in rows):
            result["status"] = "BLOCKED"
        return result
    except Exception:
        return unavailable("检查脚本异常或结果不完整，请核实本机配置。")


def check(task, source, candidate, facts):
    if not valid_text(source) or not valid_text(candidate, MAX_OUTPUT):
        raise ValueError("invalid_scope")
    validate_facts(task, facts)
    if unsafe_data((source, candidate, facts)):
        result = pending()
        result["personal"] = unavailable("内容可能包含个人信息或凭据。请先脱敏，再重新检查。")
        return result
    from . import personal_gate, upstream_gate
    upper = _layer(upstream_gate, task, source, candidate, first_layer_facts(facts))
    lower = _layer(personal_gate, task, source, candidate, facts)
    status = max((upper["status"], lower["status"]), key=("PASS", "WARN", "BLOCKED").index)
    return {"status": status, "upstream": upper, "personal": lower}
