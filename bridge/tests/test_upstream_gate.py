"""上游桥接门禁的隔离合成测试。"""

from __future__ import annotations

import json
import unittest
from unittest.mock import patch

from bridge.gates import upstream_gate as gate


def _facts(**overrides):
    facts = {
        "paradigm": "QUANTITATIVE",
        "time_state": "POST_RESULTS",
        "section": "general",
        "no_new_experiments": False,
        "partial_scope": False,
        "unconfirmed_declarations": False,
        "prover_verified": False,
        "doctor": "",
        "numbers": False,
    }
    facts.update(overrides)
    return facts


class _FakeProcess:
    def __init__(self, returncode: int, stdout: str):
        self.returncode = returncode
        self.stdout = stdout


class UpstreamGateTests(unittest.TestCase):
    def test_literature_gate_executes_and_normalizes_json(self):
        result = gate.check("1.1", None, "A neutral topic note.", _facts())
        self.assertEqual(result["status"], "PASS")
        self.assertEqual(result["counts"], {"block": 0, "warn": 0, "manual": 0})
        self.assertEqual(len(result["reports"]), 1)
        report = result["reports"][0]
        self.assertEqual(report["script"], "lit_gate_check.py")
        self.assertEqual(report["exit_code"], 0)
        self.assertEqual(report["findings"], [])

    def test_design_gate_receives_explicit_real_facts(self):
        result = gate.check(
            "3.1",
            None,
            "A neutral qualitative plan.",
            _facts(paradigm="QUALITATIVE", time_state="PRE_STUDY"),
        )
        self.assertEqual(result["status"], "PASS")
        report = result["reports"][0]
        self.assertEqual(report["script"], "design_evidence_gate.py")
        self.assertEqual(report["exit_code"], 0)

    def test_style_gate_passes_section_and_source_text(self):
        text = "未发现语法、拼写或格式错误"
        result = gate.check("6.4", text, text, _facts(section="methods"))
        self.assertEqual(result["status"], "PASS")
        report = result["reports"][0]
        self.assertEqual(report["script"], "style_and_draft_gate.py")
        self.assertEqual(report["exit_code"], 0)

    def test_audit_gate_uses_true_flags_and_blocks_fabrication(self):
        result = gate.check(
            "9.2",
            None,
            "我们已补充了实验",
            _facts(no_new_experiments=True),
        )
        self.assertEqual(result["status"], "BLOCKED")
        self.assertTrue(any(item["severity"] == "block" for item in result["findings"]))
        self.assertEqual(result["reports"][0]["script"], "audit_submission_gate.py")

    def test_audit_tail_tasks_7_4_and_7_5_are_real_dispatches(self):
        audit_facts = _facts(
            no_new_experiments=False,
            partial_scope=False,
            unconfirmed_declarations=False,
        )
        for task in ("7.4", "7.5"):
            result = gate.check(task, None, "A neutral audit note.", audit_facts)
            self.assertEqual(result["status"], "PASS")
            self.assertEqual(result["reports"][0]["script"], "audit_submission_gate.py")

    def test_task_inventory_covers_the_43_primary_slots(self):
        expected = {
            f"{chapter}.{number}"
            for chapter, size in enumerate((2, 3, 5, 3, 8, 7, 5, 4, 3, 3), 1)
            for number in range(1, size + 1)
        }
        self.assertEqual(expected - set(gate._ALL_TASKS), set())

    def test_optional_numbers_and_explicit_doctor_run_independently(self):
        result = gate.check(
            "7.1",
            "方法：纳入 3 人。",
            "结果：纳入 4 人。",
            _facts(numbers=True, doctor=True),
        )
        scripts = {report["script"] for report in result["reports"]}
        self.assertIn("check_numbers.py", scripts)
        self.assertIn("pipeline_doctor.py", scripts)
        doctor_report = next(report for report in result["reports"] if report["script"] == "pipeline_doctor.py")
        self.assertEqual(doctor_report["diagnose"]["draft_count"], 1)
        self.assertEqual(result["status"], "WARN")
        self.assertTrue(any(item["code"] == "POTENTIAL_SAMPLE_SIZE_DISCREPANCY" for item in result["findings"]))

    def test_add_tasks_have_honest_not_run_marker(self):
        result = gate.check("ADD-B", None, "An isolated add-on note.", _facts())
        self.assertEqual(result["status"], "WARN")
        self.assertFalse(result["reports"][0]["executed"])
        self.assertEqual(result["reports"][0]["findings"][0]["severity"], "manual")
        self.assertEqual(result["reports"][0]["findings"][0]["code"], "UPSTREAM_NOT_RUN")

    def test_validation_rejects_missing_fact_and_unknown_task(self):
        incomplete = _facts()
        del incomplete["partial_scope"]
        with self.assertRaises(ValueError):
            gate.validate_facts("7.1", incomplete)
        result = gate.check("7.1", None, "neutral", incomplete)
        self.assertEqual(result["status"], "BLOCKED")
        with self.assertRaises(ValueError):
            gate.validate_facts("5.9", _facts())

    def test_client_paths_are_not_accepted_as_inputs(self):
        client_path = "/" + "client-original.md"
        result = gate.check("1.1", client_path, "neutral", _facts())
        self.assertEqual(result["status"], "BLOCKED")
        result = gate.check("1.1", None, "/" + "client-candidate.md", _facts())
        self.assertEqual(result["status"], "BLOCKED")

    def test_validation_requires_only_facts_relevant_to_the_gate(self):
        self.assertIsNone(gate.validate_facts("1.1", {}))
        self.assertIsNone(gate.validate_facts("3.1", {"paradigm": "QUALITATIVE", "time_state": "PRE_STUDY"}))
        self.assertIsNone(gate.validate_facts("6.2", {"section": "results"}))
        with self.assertRaises(ValueError):
            gate.validate_facts("9.1", {"no_new_experiments": False, "partial_scope": False})

    def test_allowlist_has_no_assignment_or_selftest_scripts(self):
        allowed_names = {path.rsplit("/", 1)[-1] for path in gate._SCRIPT_FILES.values()}
        self.assertEqual(
            allowed_names,
            {
                "lit_gate_check.py",
                "design_evidence_gate.py",
                "style_and_draft_gate.py",
                "audit_submission_gate.py",
                "pipeline_doctor.py",
                "check_numbers.py",
            },
        )
        forbidden_names = {
            "lit_search_verify.py",
            "fulltext_indexer.py",
            "init_workspace.py",
            "stats_and_plot.py",
            "export_manuscript.py",
            "selftest.py",
        }
        self.assertTrue(forbidden_names.isdisjoint(allowed_names))

    def test_malformed_upstream_json_fails_closed(self):
        with patch.object(gate.process, "run_helper", return_value=_FakeProcess(0, "{}")):
            result = gate.check("1.1", None, "neutral", _facts())
        self.assertEqual(result["status"], "BLOCKED")
        self.assertEqual(result["reports"][0]["findings"][0]["code"], "INVALID_UPSTREAM_JSON")

    def test_upstream_exception_and_bad_exit_fail_closed(self):
        with patch.object(gate.process, "run_helper", side_effect=RuntimeError("synthetic")):
            result = gate.check("1.1", None, "neutral", _facts())
        self.assertEqual(result["status"], "BLOCKED")
        self.assertEqual(result["reports"][0]["findings"][0]["code"], "UPSTREAM_EXECUTION_ERROR")

        with patch.object(gate.process, "run_helper", return_value=_FakeProcess(1, "")):
            result = gate.check("1.1", None, "neutral", _facts())
        self.assertEqual(result["status"], "BLOCKED")
        self.assertEqual(result["reports"][0]["findings"][0]["code"], "UPSTREAM_EXIT_CODE")

    def test_blocked_upstream_json_has_lowercase_severity_and_safe_report(self):
        result = gate.check("1.1", None, "前人从未研究该主题。", _facts())
        self.assertEqual(result["status"], "BLOCKED")
        self.assertTrue(result["findings"])
        self.assertTrue(all(item["severity"] in {"block", "warn", "manual"} for item in result["findings"]))
        encoded = json.dumps(result, ensure_ascii=False)
        self.assertNotIn("/" + "tmp" + "/", encoded)
        self.assertNotIn("candidate.md", encoded)


if __name__ == "__main__":
    unittest.main()
