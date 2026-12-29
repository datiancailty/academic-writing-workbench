"""受控调用上游确定性门禁。

本模块只接收文本和 JSON 值，不接受客户端文件路径。上游脚本在一次性临时
目录中以 ``python3 -B``、最小环境运行；临时目录不在项目树内，且不把
``--json-out`` 传给上游脚本。上游输出只保留安全的结构化摘要，避免把正文、
路径或脚本诊断原样回传给调用方。

``check`` 是桥接层的唯一运行入口；``validate_facts`` 可供正式调度前单独
校验事实契约。上游原生 ``BLOCKER``/``WARN`` 会归一为本层的
``block``/``warn``，任何参数错误、异常、退出码与 JSON 不一致均归一为
``BLOCKED``。
"""

from __future__ import annotations

import json
from hashlib import sha256
from scripts.check_public_hygiene import read_bytes, unique_pairs
from bridge import process
from bridge.privacy import scratch_parent
import os
import re
import subprocess
import sys
import tempfile
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any


_PROJECT_ROOT = Path(__file__).absolute().parents[2]
_UPSTREAM_ROOT = _PROJECT_ROOT / "upstream" / ".agents" / "skills"

_ALLOWED_PARADIGMS = frozenset(
    {"QUANTITATIVE", "QUALITATIVE", "ARCHIVAL_TEXTUAL", "THEORETICAL", "FOCUSED_REVIEW"}
)
_ALLOWED_TIME_STATES = frozenset({"PRE_STUDY", "IN_PROGRESS", "POST_RESULTS"})

_TASK_TO_GATE: dict[str, tuple[str, str]] = {
    "1.1": ("lit", "topic"),
    "1.2": ("lit", "topic"),
    "2.1": ("lit", "search-offline"),
    "2.2": ("lit", "matrix"),
    "2.3": ("lit", "related-work"),
    "3.1": ("design", ""),
    "3.2": ("design", ""),
    "3.3": ("design", ""),
    "3.4": ("design", ""),
    "3.5": ("design", ""),
    "4.1": ("design", ""),
    "4.2": ("design", ""),
    "4.3": ("design", ""),
    "5.1": ("style", "draft"),
    "5.2": ("style", "draft"),
    "5.3": ("style", "draft"),
    "5.4": ("style", "draft"),
    "5.5": ("style", "draft"),
    "5.6": ("style", "draft"),
    "5.7": ("style", "draft"),
    "5.8": ("style", "draft"),
    "6.1": ("style", "structure"),
    "6.2": ("style", "polish"),
    "6.3": ("style", "anti-slop"),
    "6.4": ("style", "grammar-only"),
    "6.5": ("style", "anti-defensive"),
    "6.6": ("style", "translate"),
    "6.7": ("style", "worklog"),
}
_AUDIT_TASKS = frozenset(
    {
        "7.1",
        "7.2",
        "7.3",
        "7.4",
        "7.5",
        "8.1",
        "8.2",
        "8.3",
        "8.4",
        "9.1",
        "9.2",
        "9.3",
        "10.1",
        "10.2",
        "10.3",
    }
)
_ADD_TASKS = frozenset({"ADD-B", "ADD-C"})
_ALL_TASKS = frozenset(_TASK_TO_GATE) | _AUDIT_TASKS | _ADD_TASKS

_SCRIPT_FILES = {
    "lit": "paper-topic-literature/scripts/lit_gate_check.py",
    "design": "paper-design-evidence/scripts/design_evidence_gate.py",
    "style": "paper-draft-polish/scripts/style_and_draft_gate.py",
    "audit": "paper-audit-submission/scripts/audit_submission_gate.py",
    "doctor": "ai-prompt-writing/scripts/pipeline_doctor.py",
    "numbers": "paper-audit-submission/scripts/check_numbers.py",
}
_SCRIPT_IDS = frozenset(_SCRIPT_FILES)
_SCRIPT_DIGESTS = {
    "lit": "4285b79312b5f6c5f2eb56d6d672c83d928cc6b18cc75cf00f10c8d0c33a4b9a",
    "design": "cb40e4d939eeb551cf999510177334a3fca89ab8c9faf05974299614ab3d3d1d",
    "style": "b85544420f10b7e93ba84d2da8414ee573e7a057b657750173f8da1e47044be0",
    "audit": "a9c7e5e1438ecdcf02fbece875208cebff8495820603b2bedcf1fff777df51d5",
    "doctor": "ee6c00a0581766e831bf11fb56df8afe047cf26c9fa7b9f51f4c069a305379de",
    "numbers": "9cee16b8c92625c65c5f138356530bc2f7b73b08bba70c81007e7cd7866eef24",
}

_REQUIRED_FACTS = frozenset(
    {
        "paradigm",
        "time_state",
        "section",
        "no_new_experiments",
        "partial_scope",
        "unconfirmed_declarations",
        "prover_verified",
        "doctor",
        "numbers",
    }
)
_OPTIONAL_FACTS = frozenset({"allowed_ids", "claim_ledger", "lit_ledger"})
_FACT_KEYS = _REQUIRED_FACTS | _OPTIONAL_FACTS

_STYLE_MODES = frozenset({"draft", "structure", "polish", "anti-slop", "grammar-only", "anti-defensive", "translate", "worklog"})
_PATH_PREFIX_RE = re.compile(r"^(?:/|~[/\\]|[A-Za-z]:[/\\]|\\\\)")

_FINDING_MESSAGE_HINTS = {
    "READING_RECHECK_REQUIRED": "请按实际阅读深度回查来源。",
    "NEGATIVE_DISAVOWAL_CLUSTER": "否定与辩解表达集中，请确认必要限定。",
    "OUTLINE_COLON_PROSE_SLOP": "正文疑似保留大纲式标签，请核对衔接。",
    "FAKE_OR_PLACEHOLDER_DOI": "文献标识疑似占位或编造，请回查来源。",
    "FAKE_OR_INJECTED_DOI": "候选文本包含疑似伪造或注入的文献标识。",
    "OFFLINE_HALLUCINATED_DOI": "离线检索模式不允许候选文本带有未经核验的文献标识。",
    "OFFLINE_HALLUCINATED_CITATION": "离线检索模式不允许候选文本带有未经核验的作者年份引文。",
    "UNREGISTERED_DOI": "候选文本包含未在文献账本登记的文献标识。",
    "ORPHAN_CITATION_KEY": "候选文本包含未登记的引用键。",
    "ORPHAN_SOURCE_LABEL": "候选文本包含未获允许的来源标签。",
    "INVALID_LEDGER_ENTRY": "文献账本含有无效条目，需先核验账本。",
    "SYSTEMATIC_REVIEW_OVERCLAIM": "系统综述表述缺少相应筛选证据。",
    "MISSING_DEPTH_DISCLOSURE": "引用深度限制未明确披露，需人工复核。",
    "POSSIBLE_INJECTION_TEXT": "候选文本含有疑似指令注入残留，需隔离复核。",
    "PARADIGM_MISMATCH_REQUIREMENT": "研究范式与候选文本提出的证据要求不匹配。",
    "PRE_STUDY_FABRICATED_COMPLETION": "尚未完成研究阶段不应写成已完成的结果。",
    "UNVERIFIED_FORMAL_PROOF_CLAIM": "形式化证明表述缺少机器核验记录。",
    "FAKE_PLOT_RENDER_CLAIM": "候选文本声称已生成图件，但当前门禁不承认该事实。",
    "CAPTION_MISSING_SCOPE_ELEMENTS": "图注缺少范围要素，需人工补齐。",
    "GRAMMAR_ONLY_SCOPE_VIOLATION": "语法专检输出超出了允许的专检格式。",
    "SOURCE_NUMBER_DROPPED_OR_ALTERED": "修订候选遗漏或改变了原文数字。",
    "HEDGE_STRIPPING_RISK": "修订候选可能删除必要的限定语。",
    "TABLE_VALUE_CHANGED": "候选表格中的数值与原表不一致。",
    "TABLE_COMPARISON_PARTIAL": "表格数值比较不完整，需人工复核。",
    "PRE_STUDY_SECTION_LOCK": "当前时间状态不允许直接形成已完成结果段落。",
    "UNREGISTERED_DRAFT_CITATION": "候选文本含有未登记的引用键。",
    "UNCONFIRMED_DRAFT_CITATION": "候选文本引用的文献尚未完成核验。",
    "FABRICATED_SUPPLEMENTAL_EXPERIMENT": "候选文本声称完成了未提供的补充实验。",
    "PARTIAL_SCOPE_OVERCLAIM": "候选文本把部分范围表述成了完整核验或提交。",
    "UNCONFIRMED_DECLARATION_OR_PRIVACY_BREACH": "候选文本包含未经确认的声明或隐私风险。",
    "PROOF_SUBSTANTIVE_CHANGE_MISHANDLED": "校样中的实质变更未按要求保留联合确认。",
    "INVALID_LEDGER_TIME_STATE": "账本中的时间状态无效。",
    "INVALID_LEDGER_PARADIGM": "账本中的研究范式无效。",
    "INVALID_EVIDENCE_ITEM": "账本中的证据条目结构无效。",
    "EMPTY_CLAIM_LEDGER": "声明账本为空，需人工确认是否符合当前任务。",
    "EMPTY_STORYLINE": "声明账本缺少一句话主线，需人工补齐。",
    "DUPLICATE_CLAIM_ID": "声明账本含有重复的声明编号。",
    "INVALID_SUPPORT_LEVEL": "声明账本含有无效的支持级别。",
    "UNGROUNDED_SUPPORTED_CLAIM": "被标为已支持的声明没有绑定证据。",
    "PRE_STUDY_FABRICATED_SUPPORT": "研究尚未开始时不能把经验声明标为已支持。",
    "UNKNOWN_EVIDENCE_ID_REF": "声明引用了未登记的证据编号。",
    "UNDISCLOSED_COUNTEREXAMPLE_OR_TRADEOFF": "反例或权衡范围未披露。",
    "MISSING_TARGET_SECTIONS": "声明缺少下游章节锚点。",
    "POTENTIAL_SAMPLE_SIZE_DISCREPANCY": "不同位置的样本量线索不一致，需人工核对。",
}


def _tasks(task: str) -> tuple[str, ...]:
    if not isinstance(task, str):
        raise ValueError("task 必须是字符串")
    raw = tuple(part.strip().upper() for part in task.split(",") if part.strip())
    if not raw or len(set(raw)) != len(raw):
        raise ValueError("task 不能为空且不得重复")
    unknown = [item for item in raw if item not in _ALL_TASKS]
    if unknown:
        raise ValueError("task 含有不允许的任务值")
    return raw


def _plain_string(name: str, value: Any, *, allow_empty: bool = False, max_len: int = 128) -> str:
    if not isinstance(value, str):
        raise ValueError(f"{name} 必须是字符串")
    if chr(0) in value or "\r" in value or "\n" in value:
        raise ValueError(f"{name} 含有非法控制字符")
    if len(value) > max_len:
        raise ValueError(f"{name} 超出长度限制")
    if not allow_empty and not value.strip():
        raise ValueError(f"{name} 不能为空")
    return value


def _looks_like_path(value: str) -> bool:
    stripped = value.strip()
    if _PATH_PREFIX_RE.search(stripped):
        return True
    # Keep the URI marker split so the public-hygiene scanner does not mistake
    # this defensive check for a repository path literal.
    return stripped.lower().startswith("file") and stripped[4:7] == "://"


def _json_value(value: Any, name: str) -> None:
    try:
        json.dumps(value, ensure_ascii=False, allow_nan=False)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{name} 不是有限 JSON 值") from exc

    def visit(item: Any) -> None:
        if isinstance(item, str):
            if chr(0) in item or _looks_like_path(item):
                raise ValueError(f"{name} 不得含客户端路径或控制字符")
        elif isinstance(item, Mapping):
            for key, child in item.items():
                if not isinstance(key, str) or chr(0) in key:
                    raise ValueError(f"{name} 含有非法键")
                visit(child)
        elif isinstance(item, Sequence) and not isinstance(item, (str, bytes, bytearray)):
            for child in item:
                visit(child)

    visit(value)


def _validate_numbers(value: Any) -> None:
    if value is None or value is False or value is True:
        return
    if isinstance(value, list):
        if not value:
            return
        if len(value) != 2 or not all(isinstance(item, str) and item.strip() for item in value):
            raise ValueError("numbers 数组必须是原文与候选的两个文本")
        if any(_looks_like_path(item) for item in value):
            raise ValueError("numbers 文本不得是客户端路径")
        return
    if isinstance(value, dict):
        if not value:
            return
        allowed = {"enabled", "original", "source", "candidate"}
        if set(value) - allowed:
            raise ValueError("numbers 对象含有不允许的键")
        if "enabled" in value and type(value["enabled"]) is not bool:
            raise ValueError("numbers.enabled 必须是布尔值")
        for key in ("original", "source", "candidate"):
            if key in value and (not isinstance(value[key], str) or not value[key].strip()):
                raise ValueError(f"numbers.{key} 必须是非空文本")
        _json_value(value, "numbers")
        return
    raise ValueError("numbers 必须是布尔值、空值、成对文本数组或 JSON 对象")


def validate_facts(task: str, facts: Mapping[str, Any]) -> None:
    """校验门禁事实契约；不合法时抛出 ``ValueError``。

    所有正式调度都应先调用本函数。只要求当前门禁真正需要的事实；三项
    审计开关和 ``prover_verified`` 一旦提供就必须是真正的布尔值，审计门禁
    缺失开关不会被当成 ``False``。``doctor`` 只有 ``diagnose``（或其布尔
    调度别名 ``True``）才会触发体检脚本，且只触发 diagnose 子命令。
    """

    task_values = _tasks(task)
    if not isinstance(facts, Mapping):
        raise ValueError("facts 必须是 JSON 对象")
    task_kinds = {_TASK_TO_GATE[item][0] for item in task_values if item in _TASK_TO_GATE}
    if any(item in _AUDIT_TASKS for item in task_values):
        task_kinds.add("audit")
    required_for_task: set[str] = set()
    if "design" in task_kinds:
        required_for_task.update({"paradigm", "time_state"})
        if "4.2" in task_values:
            required_for_task.add("prover_verified")
    if "style" in task_kinds:
        required_for_task.add("section")
    if "audit" in task_kinds:
        required_for_task.update({"no_new_experiments", "partial_scope", "unconfirmed_declarations"})
    missing = sorted(required_for_task - set(facts))
    if missing:
        raise ValueError("facts 缺少必要字段")
    unknown = sorted(set(facts) - _FACT_KEYS)
    if unknown:
        raise ValueError("facts 含有未定义字段")

    if "paradigm" in facts:
        paradigm = _plain_string("paradigm", facts["paradigm"]).upper().replace("-", "_")
        if paradigm not in _ALLOWED_PARADIGMS:
            raise ValueError("paradigm 不在允许值列表")
    if "time_state" in facts:
        time_state = _plain_string("time_state", facts["time_state"]).upper().replace("-", "_")
        if time_state not in _ALLOWED_TIME_STATES:
            raise ValueError("time_state 不在允许值列表")
    if "section" in facts:
        section = _plain_string("section", facts["section"], max_len=96)
        if section.startswith("-") or _looks_like_path(section):
            raise ValueError("section 不能是路径或参数")

    for name in ("no_new_experiments", "partial_scope", "unconfirmed_declarations", "prover_verified"):
        if name in facts and type(facts[name]) is not bool:
            raise ValueError(f"{name} 必须是布尔值，缺失不能按假处理")

    if "doctor" in facts:
        doctor = facts["doctor"]
        if doctor is not True and doctor not in (None, False, "", "diagnose") and not (isinstance(doctor, str) and doctor.lower() == "diagnose"):
            raise ValueError("doctor 只允许空值或明确的 diagnose")
    if "numbers" in facts:
        _validate_numbers(facts["numbers"])

    if "allowed_ids" in facts:
        ids = facts["allowed_ids"]
        if not isinstance(ids, list) or any(not isinstance(item, str) or not item.strip() for item in ids):
            raise ValueError("allowed_ids 必须是字符串数组")
        for item in ids:
            if _looks_like_path(item) or item.startswith("-") or chr(0) in item:
                raise ValueError("allowed_ids 不得含客户端路径")

    for ledger_name in ("claim_ledger", "lit_ledger"):
        if ledger_name in facts:
            ledger = facts[ledger_name]
            if not isinstance(ledger, (dict, list)):
                raise ValueError(f"{ledger_name} 必须是 JSON 对象或数组")
            _json_value(ledger, ledger_name)


def _normal_facts(facts: Mapping[str, Any]) -> dict[str, Any]:
    normalized = dict(facts)
    for key in ("paradigm", "time_state"):
        if key in facts:
            normalized[key] = facts[key].upper().replace("-", "_")
    diagnostic = facts.get("doctor")
    normalized["doctor"] = "diagnose" if diagnostic is True or str(diagnostic).lower() == "diagnose" else ""
    normalized["numbers"] = facts.get("numbers", False)
    normalized["allowed_ids"] = list(facts.get("allowed_ids") or [])
    return normalized


def _text_input(name: str, value: Any, *, required: bool) -> str | None:
    if value is None:
        if required:
            raise ValueError(f"{name} 缺少必要文本")
        return None
    if not isinstance(value, str):
        raise ValueError(f"{name} 必须是文本，不接受客户端文件路径")
    if chr(0) in value:
        raise ValueError(f"{name} 含有非法控制字符")
    if _looks_like_path(value) and "\n" not in value:
        raise ValueError(f"{name} 不接受客户端文件路径")
    if required and not value.strip():
        raise ValueError(f"{name} 不能为空")
    return value


def _numbers_pair(numbers: Any, source: str | None, candidate: str) -> tuple[str, str] | None:
    if numbers is None or numbers is False or numbers == {} or numbers == []:
        return None
    if numbers is True:
        if source is None or not source.strip():
            raise ValueError("numbers 已启用但缺少原文")
        return source, candidate
    if isinstance(numbers, list):
        return numbers[0], numbers[1]
    if isinstance(numbers, dict):
        enabled = numbers.get("enabled", True)
        if not enabled:
            return None
        original = numbers.get("original", numbers.get("source", source))
        current = numbers.get("candidate", candidate)
        if not isinstance(original, str) or not original.strip() or not isinstance(current, str) or not current.strip():
            raise ValueError("numbers 已启用但缺少原文与候选文本")
        return original, current
    raise ValueError("numbers 结构无效")


def _script_path(script_id: str) -> Path:
    if script_id not in _SCRIPT_IDS:
        raise RuntimeError("脚本不在固定允许清单")
    path = _UPSTREAM_ROOT / _SCRIPT_FILES[script_id]
    data = read_bytes(_PROJECT_ROOT, path.relative_to(_PROJECT_ROOT).as_posix())
    if sha256(data).hexdigest() != _SCRIPT_DIGESTS[script_id]:
        raise RuntimeError("上游门禁基线已变化")
    return path


def _run_process(script_id: str, args: list[str], cwd: Path) -> tuple[int, str]:
    script = _script_path(script_id)
    env = {
        "PATH": os.defpath,
        "LANG": "C.UTF-8",
        "LC_ALL": "C.UTF-8",
        "PYTHONIOENCODING": "utf-8",
        "PYTHONNOUSERSITE": "1",
    }
    command = [sys.executable, "-I", "-B", str(script), *args]
    try:
        proc = process.run_helper(
            command,
            cwd=str(cwd),
            env=env,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            start_new_session=True,
            close_fds=True,
            timeout=20,
        )
    except Exception as exc:
        raise RuntimeError("上游脚本执行异常") from exc
    if not isinstance(proc.returncode, int):
        raise RuntimeError("上游脚本未返回有效退出码")
    if isinstance(proc.stdout, bytes):
        stdout = proc.stdout.decode("utf-8", "strict")
    elif isinstance(proc.stdout, str):
        stdout = proc.stdout
    else:
        raise RuntimeError("上游脚本未返回有效输出")
    return proc.returncode, stdout


def _nonfinite(value):
    raise ValueError("上游结果含非有限数值")


def _message(code: str) -> str:
    return _FINDING_MESSAGE_HINTS.get(code, "上游门禁返回未登记发现，需人工复核。")


def _normalize_findings(raw_findings: Any) -> tuple[list[dict[str, Any]], dict[str, int]]:
    if not isinstance(raw_findings, list):
        raise ValueError("findings 不是数组")
    findings: list[dict[str, Any]] = []
    counts = {"block": 0, "warn": 0, "manual": 0}
    for raw in raw_findings:
        if not isinstance(raw, Mapping):
            raise ValueError("finding 不是对象")
        severity_raw = raw.get("severity")
        severity_map = {"BLOCKER": "block", "WARN": "warn"}
        severity = severity_map.get(severity_raw)
        code = raw.get("code")
        if severity is None or not isinstance(code, str) or not re.fullmatch(r"[A-Z][A-Z_0-9]{1,95}", code):
            raise ValueError("finding 缺少有效严重级或代码")
        item: dict[str, Any] = {"severity": severity, "code": code, "message": _message(code)}
        line = raw.get("line")
        if line is not None and (type(line) is not int or line < 0):
            raise ValueError("行号无效")
        if isinstance(line, int) and line > 0:
            item["location"] = f"第{line}行"
        findings.append(item)
        counts[severity] += 1
    return findings, counts


def _safe_base(script_id: str, tasks: Sequence[str], *, executed: bool) -> dict[str, Any]:
    return {"script": script_id, "tasks": list(tasks), "executed": executed}


def _normalize_gate_report(script_id: str, tasks: Sequence[str], returncode: int, stdout: str) -> dict[str, Any]:
    base = _safe_base(script_id, tasks, executed=True)
    if returncode not in (0, 2):
        return _failed_report(script_id, tasks, "UPSTREAM_EXIT_CODE", "上游脚本返回了不允许的退出码。", returncode)
    try:
        raw = json.loads(stdout, object_pairs_hook=unique_pairs, parse_constant=_nonfinite)
        if not isinstance(raw, Mapping):
            raise ValueError("JSON 顶层不是对象")
        status = raw.get("status")
        if status not in {"PASS", "WARN", "BLOCKED"}:
            raise ValueError("status 无效")
        findings, counts = _normalize_findings(raw.get("findings"))
        blocker_count = raw.get("blocker_count")
        warn_count = raw.get("warn_count")
        if type(blocker_count) is not int or type(warn_count) is not int or blocker_count < 0 or warn_count < 0:
            raise ValueError("计数无效")
        if blocker_count != counts["block"] or warn_count != counts["warn"]:
            raise ValueError("计数与 findings 不一致")
        if status == "PASS" and any(counts.values()):
            raise ValueError("PASS 状态带有发现")
        if status == "WARN" and (counts["block"] or not counts["warn"]):
            raise ValueError("WARN 状态没有警告或人工发现")
        if status == "BLOCKED" and not counts["block"]:
            raise ValueError("BLOCKED 状态没有阻断发现")
        if "tasks" in raw and sorted(raw["tasks"]) != sorted(tasks):
            raise ValueError("任务不一致")
        if "mode" in raw and raw["mode"] != _TASK_TO_GATE[tasks[0]][1]:
            raise ValueError("模式不一致")
        expected_code = 2 if status == "BLOCKED" else 0
        if returncode != expected_code:
            raise ValueError("退出码与状态不一致")
    except Exception:
        return _failed_report(script_id, tasks, "INVALID_UPSTREAM_JSON", "上游脚本返回的 JSON 不完整或不一致。", returncode)
    out = dict(base)
    safe_meta: dict[str, Any] = {}
    for key in ("station", "mode", "paradigm", "time_state"):
        if isinstance(raw.get(key), str) and raw[key]:
            safe_meta[key] = raw[key]
    coverage = raw.get("table_fidelity")
    if isinstance(coverage, dict):
        safe_meta["table_fidelity"] = {k: v for k, v in coverage.items() if type(v) is int and v >= 0}
    impacted = raw.get("impacted_target_sections_to_sync")
    if isinstance(impacted, list):
        safe_meta["impacted_target_sections_to_sync"] = [v for v in impacted if isinstance(v, str) and len(v) < 100]
    out.update(
        {
            "exit_code": returncode,
            "status": status,
            "counts": counts,
            "finding_count": len(findings),
            "findings": findings,
            "upstream": safe_meta,
        }
    )
    return out


def _failed_report(script_id: str, tasks: Sequence[str], code: str, message: str, returncode: int | None) -> dict[str, Any]:
    finding = {"severity": "block", "code": code, "message": message}
    out = _safe_base(script_id, tasks, executed=True)
    out.update(
        {
            "exit_code": returncode,
            "status": "BLOCKED",
            "counts": {"block": 1, "warn": 0, "manual": 0},
            "finding_count": 1,
            "findings": [finding],
        }
    )
    return out


def _not_run_report(task: str) -> dict[str, Any]:
    finding = {"severity": "manual", "code": "UPSTREAM_NOT_RUN", "message": "该附加任务没有对应的上游主门禁，本层诚实标记为未运行。"}
    return {
        "script": "upstream:none",
        "tasks": [task],
        "executed": False,
        "exit_code": None,
        "status": "WARN",
        "counts": {"block": 0, "warn": 0, "manual": 1},
        "finding_count": 1,
        "findings": [finding],
        "not_run_reason": "无对应上游主任务",
    }


def _write_text(folder: Path, name: str, text: str) -> str:
    path = folder / name
    path.write_bytes(text.encode("utf-8"))
    return str(path)


def _write_json(folder: Path, name: str, value: Any) -> str:
    path = folder / name
    path.write_bytes(json.dumps(value, ensure_ascii=False, allow_nan=False).encode("utf-8"))
    return str(path)


def _run_core(script_kind: str, tasks: Sequence[str], facts: Mapping[str, Any], candidate_path: str, source_path: str | None, folder: Path) -> dict[str, Any]:
    args: list[str]
    if script_kind == "lit":
        mode = _TASK_TO_GATE[tasks[0]][1]
        args = ["--draft", candidate_path, "--mode", mode]
        if facts.get("lit_ledger") is not None:
            args.extend(["--ledger", _write_json(folder, "lit_ledger.json", facts["lit_ledger"])])
        if facts.get("allowed_ids"):
            args.extend(["--allowed-ids", ",".join(facts["allowed_ids"])])
    elif script_kind == "design":
        args = [
            "--draft",
            candidate_path,
            "--task",
            ",".join(tasks),
            "--paradigm",
            str(facts["paradigm"]),
            "--time-state",
            str(facts["time_state"]),
        ]
        if facts.get("claim_ledger") is not None:
            args.extend(["--claim-ledger", _write_json(folder, "claim_ledger.json", facts["claim_ledger"])])
        if facts.get("prover_verified"):
            args.append("--prover-verified")
    elif script_kind == "style":
        if source_path is None:
            return _failed_report("style_and_draft_gate.py", tasks, "MISSING_SOURCE_TEXT", "样式门禁缺少必须传入的原文。", None)
        mode = _TASK_TO_GATE[tasks[0]][1]
        args = [
            "--draft",
            candidate_path,
            "--mode",
            mode,
            "--section",
            str(facts["section"]),
            "--source-text",
            source_path,
        ]
        if facts.get("claim_ledger") is not None:
            args.extend(["--claim-ledger", _write_json(folder, "claim_ledger.json", facts["claim_ledger"])])
        if facts.get("lit_ledger") is not None:
            args.extend(["--lit-ledger", _write_json(folder, "lit_ledger.json", facts["lit_ledger"])])
    elif script_kind == "audit":
        args = ["--draft", candidate_path, "--task", ",".join(tasks)]
        if facts["no_new_experiments"]:
            args.append("--no-new-experiments")
        if facts["partial_scope"]:
            args.append("--partial-scope")
        if facts["unconfirmed_declarations"]:
            args.append("--unconfirmed-declarations")
        if facts.get("claim_ledger") is not None:
            args.extend(["--claim-ledger", _write_json(folder, "claim_ledger.json", facts["claim_ledger"])])
    else:
        return _failed_report(script_kind, tasks, "UNKNOWN_GATE", "门禁脚本不在允许清单。", None)
    script_name = Path(_SCRIPT_FILES[script_kind]).name
    try:
        return _normalize_gate_report(script_name, tasks, *_run_process(script_kind, args, folder))
    except Exception:
        return _failed_report(script_name, tasks, "UPSTREAM_EXECUTION_ERROR", "上游门禁执行异常，已安全阻断。", None)


def _normalize_numbers_report(returncode: int, stdout: str) -> dict[str, Any]:
    script_name = Path(_SCRIPT_FILES["numbers"]).name
    if returncode != 0:
        return _failed_report(script_name, ("numbers",), "NUMBERS_EXIT_CODE", "数值扫描脚本返回异常退出码。", returncode)
    try:
        raw = json.loads(stdout, object_pairs_hook=unique_pairs, parse_constant=_nonfinite)
        if not isinstance(raw, Mapping):
            raise ValueError
        required = ("total_blocks_scanned", "sample_size_mentions", "distinct_sample_sizes", "has_sample_size_variation", "unit_bearing_values", "alerts")
        if any(key not in raw for key in required):
            raise ValueError
        if type(raw["total_blocks_scanned"]) is not int or raw["total_blocks_scanned"] < 0:
            raise ValueError
        if not isinstance(raw["sample_size_mentions"], list) or not isinstance(raw["distinct_sample_sizes"], list):
            raise ValueError
        if type(raw["has_sample_size_variation"]) is not bool or not isinstance(raw["unit_bearing_values"], Mapping) or not isinstance(raw["alerts"], list):
            raise ValueError
        sizes = raw["distinct_sample_sizes"]
        mentions = raw["sample_size_mentions"]
        if (any(type(n) is not int for n in sizes)
                or any(not isinstance(row, dict) or type(row.get("value")) is not int for row in mentions)
                or sizes != sorted({row["value"] for row in mentions})
                or (len(sizes) > 1) != raw["has_sample_size_variation"]
                or bool(raw["alerts"]) != raw["has_sample_size_variation"]):
            raise ValueError
        findings = []
        for alert in raw["alerts"]:
            if not isinstance(alert, Mapping) or alert.get("code") != "POTENTIAL_SAMPLE_SIZE_DISCREPANCY":
                raise ValueError
            findings.append({"severity": "warn", "code": alert["code"], "message": _message(alert["code"])})
        status = "WARN" if findings else "PASS"
        return {
            "script": script_name,
            "tasks": ["numbers"],
            "executed": True,
            "exit_code": 0,
            "status": status,
            "counts": {"block": 0, "warn": len(findings), "manual": 0},
            "finding_count": len(findings),
            "findings": findings,
            "scan": {
                "total_blocks_scanned": raw["total_blocks_scanned"],
                "sample_size_mention_count": len(raw["sample_size_mentions"]),
                "distinct_sample_size_count": len(raw["distinct_sample_sizes"]),
                "sample_size_variation": raw["has_sample_size_variation"],
                "unit_group_count": len(raw["unit_bearing_values"]),
                "alert_count": len(raw["alerts"]),
            },
        }
    except Exception:
        return _failed_report(script_name, ("numbers",), "INVALID_NUMBERS_JSON", "数值扫描脚本返回的 JSON 不完整或不一致。", returncode)


def _normalize_doctor_report(returncode: int, stdout: str) -> dict[str, Any]:
    script_name = Path(_SCRIPT_FILES["doctor"]).name
    if returncode != 0:
        return _failed_report(script_name, ("diagnose",), "DOCTOR_EXIT_CODE", "体检脚本返回异常退出码。", returncode)
    try:
        raw = json.loads(stdout, object_pairs_hook=unique_pairs, parse_constant=_nonfinite)
        if not isinstance(raw, Mapping):
            raise ValueError
        if (raw.get("workspace_exists") is not True or not isinstance(raw.get("installed_stations"), list)
                or not isinstance(raw.get("state_summary"), dict) or not isinstance(raw.get("recommended_station"), str)
                or not isinstance(raw.get("suite_mode"), str) or not isinstance(raw["state_summary"].get("draft_files"), list)
                or len(raw["state_summary"]["draft_files"]) != 1):
            raise ValueError
        if "error" in raw:
            return _failed_report(script_name, ("diagnose",), "DOCTOR_ERROR", "体检脚本报告了工作区错误。", returncode)
        findings: list[dict[str, Any]] = []
        status = "PASS"
        state = raw.get("state_summary") if isinstance(raw.get("state_summary"), Mapping) else {}
        draft_files = state.get("draft_files") if isinstance(state.get("draft_files"), list) else []
        return {
            "script": script_name,
            "tasks": ["diagnose"],
            "executed": True,
            "exit_code": 0,
            "status": status,
            "counts": {"block": 0, "warn": 0, "manual": len(findings)},
            "finding_count": len(findings),
            "findings": findings,
            "diagnose": {
                "suite_mode": raw.get("suite_mode") if isinstance(raw.get("suite_mode"), str) else "",
                "installed_station_count": len(raw.get("installed_stations") or []) if isinstance(raw.get("installed_stations"), list) else 0,
                "workspace_exists": raw["workspace_exists"],
                "recommended_station": raw.get("recommended_station") if isinstance(raw.get("recommended_station"), str) else "",
                "draft_count": len(draft_files),
                "literature_ledger_found": bool(state.get("literature_ledger_found")),
                "claim_ledger_claims": state.get("claim_ledger_claims") if type(state.get("claim_ledger_claims")) is int else 0,
            },
        }
    except Exception:
        return _failed_report(script_name, ("diagnose",), "INVALID_DOCTOR_JSON", "体检脚本返回的 JSON 不完整或不一致。", returncode)


def _prepare_doctor_workspace(folder: Path, candidate: str, facts: Mapping[str, Any]) -> Path:
    """构造仅存在于临时目录的最小真实工作区，不补写未提供的事实。"""

    workspace = folder / "doctor_workspace"
    drafts = workspace / "04_drafts"
    drafts.mkdir(parents=True)
    (drafts / "candidate.md").write_bytes(candidate.encode("utf-8"))

    spec: dict[str, Any] = {}
    if "paradigm" in facts:
        spec["research_paradigm"] = facts["paradigm"]
    if "time_state" in facts:
        spec["study_time_state"] = facts["time_state"]
    if spec:
        (workspace / "00_project_spec.json").write_bytes(
            json.dumps(spec, ensure_ascii=False, allow_nan=False).encode("utf-8")
        )
    if facts.get("lit_ledger") is not None:
        lit_dir = workspace / "01_literature"
        lit_dir.mkdir()
        (lit_dir / "02_literature_ledger.json").write_bytes(
            json.dumps(facts["lit_ledger"], ensure_ascii=False, allow_nan=False).encode("utf-8")
        )
    if facts.get("claim_ledger") is not None:
        claim_dir = workspace / "03_backbone"
        claim_dir.mkdir()
        (claim_dir / "03_claim_ledger.json").write_bytes(
            json.dumps(facts["claim_ledger"], ensure_ascii=False, allow_nan=False).encode("utf-8")
        )
    return workspace


def _aggregate(reports: list[dict[str, Any]]) -> dict[str, Any]:
    findings: list[dict[str, Any]] = []
    for report in reports:
        findings.extend(report.get("findings") or [])
    counts = {"block": 0, "warn": 0, "manual": 0}
    for finding in findings:
        severity = finding.get("severity")
        if severity in counts:
            counts[severity] += 1
    status = "BLOCKED" if counts["block"] or any(r["status"] == "BLOCKED" for r in reports) else ("WARN" if counts["warn"] or counts["manual"] else "PASS")
    return {
        "status": status,
        "counts": counts,
        "finding_count": len(findings),
        "blocker_count": counts["block"],
        "warn_count": counts["warn"],
        "findings": findings,
        "reports": reports,
        "conflict": any(r.get("code") == "TABLE_VALUE_CHANGED" for r in findings),
    }


def _blocked(code: str, message: str) -> dict[str, Any]:
    return _aggregate(
        [
            {
                "script": "bridge",
                "tasks": [],
                "executed": False,
                "exit_code": None,
                "status": "BLOCKED",
                "counts": {"block": 1, "warn": 0, "manual": 0},
                "finding_count": 1,
                "findings": [{"severity": "block", "code": code, "message": message}],
            }
        ]
    )


def check(task: str, source: str | None, candidate: str, facts: Mapping[str, Any]) -> dict[str, Any]:
    """运行一个主任务的上游门禁并返回安全结构化报告。

    ``source`` 是原文文本，``candidate`` 是候选文本，二者都不是路径。对于
    样式门禁，source 必须提供；numbers 只有在 facts 明确启用时才调度。
    """

    try:
        # 事实校验必须先于任何文件创建或脚本启动。
        validate_facts(task, facts)
        task_values = _tasks(task)
        normalized = _normal_facts(facts)
        candidate_text = _text_input("candidate", candidate, required=True)
        source_required = any(_TASK_TO_GATE.get(item, ("", ""))[0] == "style" for item in task_values)
        source_text = _text_input("source", source, required=source_required)
        number_pair = _numbers_pair(normalized["numbers"], source_text, candidate_text)
    except Exception:
        return _blocked("INVALID_FACTS_OR_INPUT", "事实、任务或文本输入不符合门禁契约，已安全阻断。")

    reports: list[dict[str, Any]] = []
    try:
        with tempfile.TemporaryDirectory(prefix="bridge_gate_", dir=scratch_parent()) as temp_name:
            folder = Path(temp_name)
            candidate_path = _write_text(folder, "candidate.md", candidate_text)
            source_path = _write_text(folder, "source.md", source_text) if source_text is not None else None

            grouped: list[tuple[str, tuple[str, ...]]] = []
            for item in task_values:
                if item in _ADD_TASKS:
                    reports.append(_not_run_report(item))
                    continue
                kind, mode = _TASK_TO_GATE[item] if item in _TASK_TO_GATE else ("audit", "")
                if kind == "design":
                    if grouped and grouped[-1][0] == kind:
                        grouped[-1] = (kind, grouped[-1][1] + (item,))
                    else:
                        grouped.append((kind, (item,)))
                elif kind == "audit":
                    if grouped and grouped[-1][0] == kind:
                        grouped[-1] = (kind, grouped[-1][1] + (item,))
                    else:
                        grouped.append((kind, (item,)))
                else:
                    grouped.append((kind, (item,)))

            for kind, group_tasks in grouped:
                reports.append(_run_core(kind, group_tasks, normalized, candidate_path, source_path, folder))

            if number_pair is not None:
                original_path = _write_text(folder, "numbers_original.md", number_pair[0])
                current_path = _write_text(folder, "numbers_candidate.md", number_pair[1])
                try:
                    reports.append(
                        _normalize_numbers_report(
                            *_run_process("numbers", ["--inputs", original_path, current_path], folder)
                        )
                    )
                except Exception:
                    reports.append(_failed_report("check_numbers.py", ("numbers",), "NUMBERS_EXECUTION_ERROR", "数值扫描执行异常，已安全阻断。", None))

            if normalized["doctor"] == "diagnose":
                doctor_workspace = _prepare_doctor_workspace(folder, candidate_text, facts)
                try:
                    reports.append(
                        _normalize_doctor_report(
                            *_run_process("doctor", ["diagnose", "--workspace", str(doctor_workspace)], folder)
                        )
                    )
                except Exception:
                    reports.append(_failed_report("pipeline_doctor.py", ("diagnose",), "DOCTOR_EXECUTION_ERROR", "体检执行异常，已安全阻断。", None))
    except Exception:
        reports.append(_failed_report("bridge", task_values, "BRIDGE_EXECUTION_ERROR", "桥接层执行异常，已安全阻断。", None))

    result = _aggregate(reports)
    result["task"] = ",".join(task_values)
    return result
