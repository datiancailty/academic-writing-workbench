"""Run every main task against the read-only scripts; verify the real command boundary."""
import json
from pathlib import Path
import subprocess
import unittest
from unittest.mock import patch

from bridge.gates import TASKS, check, upstream_gate as gate


class Commands(unittest.TestCase):
    def test_all_tasks_and_six_allowed_files(self):
        called = []
        actual = gate.process.run_helper

        def inspect(argv, **kwargs):
            self.assertEqual(argv[1:3], ["-I", "-B"])
            script = Path(argv[3])
            self.assertNotIn("--json-out", argv)
            self.assertNotIn("--out-json", argv)
            self.assertTrue(script.is_absolute() and script.is_relative_to(gate._UPSTREAM_ROOT))
            self.assertFalse(kwargs.get("shell", False))
            self.assertEqual(kwargs["stdin"], subprocess.DEVNULL)
            self.assertTrue(kwargs["start_new_session"] and kwargs["close_fds"])
            self.assertNotIn("OPENAI_API_KEY", kwargs["env"])
            called.append((script, argv[4:]))
            return actual(argv, **kwargs)

        def value(args, name):
            return args[args.index(name) + 1]

        allowed = {gate._script_path(key) for key in gate._SCRIPT_IDS}
        other = set(gate._UPSTREAM_ROOT.glob("*/scripts/*.py")) - allowed
        self.assertEqual(len(allowed), 6)
        self.assertEqual(len(other), 10)
        self.assertEqual(sum(p.name == "selftest.py" for p in other), 5)
        source = "同一范围的合成材料。"
        tasks = sorted(TASKS - {"ADD-B", "ADD-C"})
        self.assertEqual(len(tasks), 43)
        for task in tasks:
            ch = int(task.split(".")[0])
            facts = {}
            if ch in (3, 4):
                facts.update(paradigm="ARCHIVAL_TEXTUAL", time_state="PRE_STUDY", prover_verified=task == "4.2")
            if ch in (5, 6):
                facts["section"] = "results"
            if ch >= 7:
                facts.update(no_new_experiments=True, partial_scope=task != "9.1", unconfirmed_declarations=True)
            if task == "6.3":
                facts.update(doctor=True, numbers=True)
            before = len(called)
            with patch.object(gate.process, "run_helper", side_effect=inspect):
                report = check(task, source, source, facts)["upstream"]
            self.assertEqual(len(called) - before, 3 if task == "6.3" else 1, task)
            self.assertEqual(len(report["reports"]), len(called) - before)
            for entry in report["reports"]:
                self.assertIn(entry["exit_code"], (0, 2))
                self.assertTrue(entry["executed"])
                self.assertFalse(any(row["code"].startswith("INVALID_") for row in entry["findings"]), task)
            first, args = called[before]
            self.assertIn("--draft", args)
            if ch in (1, 2):
                self.assertEqual(first.name, "lit_gate_check.py")
                expected = {"2.1": "search-offline", "2.2": "matrix", "2.3": "related-work"}
                self.assertEqual(value(args, "--mode"), expected.get(task, "topic"))
            if ch in (3, 4):
                self.assertEqual(value(args, "--paradigm"), "ARCHIVAL_TEXTUAL")
                self.assertEqual(value(args, "--time-state"), "PRE_STUDY")
                self.assertEqual("--prover-verified" in args, task == "4.2")
            if ch in (5, 6):
                self.assertEqual(value(args, "--section"), "results")
                self.assertNotEqual(value(args, "--source-text"), value(args, "--draft"))
                if task == "6.7":
                    self.assertEqual(value(args, "--mode"), "worklog")
            if ch >= 7:
                self.assertEqual(value(args, "--task"), task)
                self.assertIn("--no-new-experiments", args)
                self.assertEqual("--partial-scope" in args, task != "9.1")
                self.assertIn("--unconfirmed-declarations", args)
        self.assertEqual({p for p, _ in called}, allowed)
        self.assertFalse(other.intersection({p for p, _ in called}))
        self.assertEqual(next(args for p, args in called if p.name == "pipeline_doctor.py")[:2],
                         ["diagnose", "--workspace"])
        self.assertEqual(len(next(args for p, args in called if p.name == "check_numbers.py")), 3)
        self.assertEqual(len(called), 45)

    def test_inconsistent_reports_and_corrupt_diagnostics(self):
        minimal = {"status": "PASS", "blocker_count": 0, "warn_count": 0, "findings": []}
        blocked = {"status": "BLOCKED", "blocker_count": 1, "warn_count": 0,
                   "findings": [{"code": "TABLE_VALUE_CHANGED", "severity": "BLOCKER", "line": 3}]}
        warn = {"code": "TABLE_COMPARISON_PARTIAL", "severity": "WARN", "line": None}
        for code, raw in [(2, json.dumps(minimal)), (0, json.dumps(blocked)), (2, "usage"),
                          (0, json.dumps({**minimal, "warn_count": 1})),
                          (0, json.dumps({**minimal, "warn_count": False})),
                          (0, json.dumps({**minimal, "findings": [warn]})),
                          (0, json.dumps({**minimal, "status": "WARN", "findings": [warn], "warn_count": 2})),
                          (0, json.dumps({**blocked, "status": "WARN", "warn_count": 1,
                                          "findings": blocked["findings"] + [warn]})),
                          (0, '{"status":"PASS",' + json.dumps(minimal)[1:])]:
            r = gate._normalize_gate_report("style_and_draft_gate.py", ["6.3"], code, raw)
            self.assertEqual(r["status"], "BLOCKED")
            self.assertEqual(r["findings"][0]["code"], "INVALID_UPSTREAM_JSON")
        self.assertEqual(gate._normalize_doctor_report(0, '{"workspace_exists":true}')["status"], "BLOCKED")
        self.assertEqual(gate._normalize_numbers_report(0, "{}")["status"], "BLOCKED")

    def test_actual_table_conflict_and_pre_study(self):
        before = "|组别|读数|\n|---|---|\n|甲|12|\n|乙|14|"
        after = before.replace("|甲|12|", "|甲|14|").replace("|乙|14|", "|乙|12|")
        result = check("6.2", before, after, {"section": "results"})
        self.assertTrue(result["upstream"]["conflict"])
        self.assertEqual(result["status"], "BLOCKED")
        self.assertTrue(any(r["code"] == "TABLE_VALUE_CHANGED" for r in result["upstream"]["findings"]))
        for key in ("paradigm", "time_state"):
            facts = {"paradigm": "QUANTITATIVE", "time_state": "PRE_STUDY"}
            del facts[key]
            with self.assertRaises(ValueError):
                check("3.1", before, after, facts)
