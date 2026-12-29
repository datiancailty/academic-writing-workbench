"""Focused unit tests for the deterministic personal gate."""

from __future__ import annotations

from contextlib import contextmanager
import unittest
from unittest.mock import patch

from bridge.gates.personal_gate import check


@contextmanager
def privacy_clean():
    with patch("bridge.gates.personal_gate.is_sensitive", return_value=False):
        yield


class PersonalGateTests(unittest.TestCase):
    def assert_codes(self, report, *codes):
        present = {item["code"] for item in report["findings"]}
        for code in codes:
            self.assertIn(code, present, (code, present))

    def test_clean_same_scope_preserves_title_number_and_quote(self):
        text = "2.3 结果。研究称“不是替代，而是补充”。样本为+3.5%，见[23]。"
        with privacy_clean():
            report = check("2.3", text, text, {"terms": []})
        self.assertEqual(report["status"], "PASS")
        self.assertEqual(report["metrics"]["source_chars"], report["metrics"]["candidate_chars"])
        self.assertEqual(report["metrics"]["length_ratio"], 1.0)
        self.assertEqual(report["metrics"]["number_missing_count"], 0)
        self.assertEqual(report["metrics"]["citation_missing_count"], 0)
        self.assertFalse(report["metrics"]["ai_tested"])
        self.assertIsNone(report["metrics"]["ai_rate"])

    def test_numeric_sign_percentage_and_citation_drift_blocks(self):
        source = "样本为+3.5%，见[23]。"
        candidate = "样本为3.5%，见[24]。"
        with privacy_clean():
            report = check("6.2", source, candidate, {})
        self.assertEqual(report["status"], "BLOCKED")
        self.assert_codes(report, "numeric-drift", "citation-drift")
        self.assertGreater(report["metrics"]["number_missing_count"], 0)
        self.assertGreater(report["metrics"]["citation_missing_count"], 0)

    def test_unicode_non_whitespace_length_is_soft_warning(self):
        source = "甲" * 100
        candidate = "乙" * 90
        with privacy_clean():
            report = check("6.2", source, candidate, {})
        self.assertEqual(report["status"], "WARN")
        self.assert_codes(report, "length-soft-range")
        self.assertEqual(report["metrics"]["source_chars"], 100)
        self.assertEqual(report["metrics"]["candidate_chars"], 90)
        self.assertEqual(report["metrics"]["length_ratio"], 0.9)

    def test_length_ratio_is_not_reported_for_unpaired_ranges(self):
        with privacy_clean():
            report = check("6.2", "甲" * 20, "乙" * 30, {"same_scope": False})
        self.assertIsNone(report["metrics"]["length_ratio"])
        self.assertFalse(report["metrics"]["length_ratio_measured"])

    def test_formal_term_must_be_short_and_present_in_both_versions(self):
        source = "这是一个特别长的术语链的的的的对象。"
        candidate = "这是一个特别长的术语链的的的的对象。"
        with privacy_clean():
            report = check("6.3", source, candidate, {"terms": [source, "不存在的术语"]})
        self.assertGreater(report["metrics"]["formal_terms_rejected"], 0)
        self.assert_codes(report, "modifier-chain")

    def test_direct_quote_is_exempt_but_new_unquoted_cliche_is_not(self):
        source = "原文引述“不是删去，而是保留”。"
        quoted_same = "原文引述“不是删去，而是保留”。"
        with privacy_clean():
            quoted = check("6.3", source, quoted_same, {})
        self.assertNotIn("negative-positive-cliche", {item["code"] for item in quoted["findings"]})

        unquoted = "不是删去，而是保留。"
        with privacy_clean():
            changed = check("6.3", source, unquoted, {})
        self.assert_codes(changed, "negative-positive-cliche")

    def test_literature_review_lead_in_only_once_per_paragraph(self):
        candidate = "已有研究表明样本较小，相关研究显示方向一致。"
        with privacy_clean():
            report = check("2.3", candidate, candidate, {})
        self.assertEqual(report["status"], "BLOCKED")
        self.assert_codes(report, "literature-lead-in-density")
        self.assertEqual(report["metrics"]["literature_lead_in_max"], 2)

        one = "已有研究表明样本较小，方向仍需核对。"
        with privacy_clean():
            clean = check("2.3", one, one, {})
        self.assertNotIn("literature-lead-in-density", {item["code"] for item in clean["findings"]})

    def test_heuristics_cover_modifier_cluster_short_long_vague_and_repeated_structure(self):
        short = "短句。"
        long_sentence = "本研究" + "对样本进行分析并完成比较并建立模型并验证结果了" * 8 + "。"
        vague = "其结果支持该结论，它与其条件一致。"
        candidate = short + long_sentence + vague
        with privacy_clean():
            report = check("6.3", candidate, candidate, {})
        self.assertEqual(report["status"], "WARN")
        self.assert_codes(report, "isolated-short-sentence", "overloaded-sentence",
                          "dense-verb-object", "repeated-dui-jinxing", "vague-reference-density")
        self.assertGreater(report["metrics"]["dui_jinxing_count"], 1)
        self.assertGreater(report["metrics"]["vague_pronoun_count"], 2)

    def test_repeated_dui_jinxing_counts_each_match_and_locates_by_sentence(self):
        candidate = "对甲进行分析，对乙进行比较。"
        with privacy_clean():
            report = check("6.3", candidate, candidate, {})
        self.assertEqual(report["metrics"]["dui_jinxing_count"], 2)
        self.assertEqual(report["counts"]["repeated-dui-jinxing"], 1)
        findings = [item for item in report["findings"] if item["code"] == "repeated-dui-jinxing"]
        self.assertEqual([item["location"] for item in findings], ["第1段第1句"])

        english_comma = "对甲进行分析, 对乙进行比较。"
        with privacy_clean():
            english = check("6.3", english_comma, english_comma, {})
        self.assertEqual(english["metrics"]["dui_jinxing_count"], 2)
        self.assertEqual(english["counts"]["repeated-dui-jinxing"], 1)

        across = "对甲进行分析。对乙进行比较。"
        with privacy_clean():
            separated = check("6.3", across, across, {})
        self.assertEqual(separated["counts"]["repeated-dui-jinxing"], 2)
        self.assertEqual(
            [item["location"] for item in separated["findings"]
             if item["code"] == "repeated-dui-jinxing"],
            ["第1段第1句", "第1段第2句"],
        )

        single = "对甲进行分析。"
        with privacy_clean():
            one = check("6.3", single, single, {})
        self.assertEqual(one["metrics"]["dui_jinxing_count"], 1)
        self.assertNotIn("repeated-dui-jinxing", one["counts"])

        boundary = "相对甲进行分析。针对乙进行比较。"
        with privacy_clean():
            bounded = check("6.3", boundary, boundary, {})
        self.assertEqual(bounded["metrics"]["dui_jinxing_count"], 0)
        self.assertNotIn("repeated-dui-jinxing", bounded["counts"])

    def test_dui_jinxing_never_bridges_sentence_or_line_boundaries(self):
        for boundary in (". ", "\r", "\r\n", "\u2028"):
            text = "对照组" + boundary + "进行下一轮测试。对乙进行比较。"
            with self.subTest(boundary=repr(boundary)), privacy_clean():
                report = check("6.3", text, text, {})
                self.assertEqual(report["metrics"]["dui_jinxing_count"], 1)
                self.assertNotIn("repeated-dui-jinxing", report["counts"])

    def test_blank_sentence_fragments_are_filtered_but_real_short_sentence_kept(self):
        text = "这是一个完整句子。\n \t\u3000\u00a0\u2003\n短句。"
        with privacy_clean():
            report = check("6.3", text, text, {})
        self.assertEqual(report["metrics"]["sentences"], [2, 2])
        short = [item for item in report["findings"] if item["code"] == "isolated-short-sentence"]
        self.assertEqual(report["counts"]["isolated-short-sentence"], 1)
        self.assertEqual([item["location"] for item in short], ["第3段第1句"])

    def test_mixed_blank_lines_without_a_real_short_sentence_are_negative(self):
        text = "这是一个完整句子。\n \t\u3000\u00a0\u2003\n\u2009"
        with privacy_clean():
            report = check("6.3", text, text, {})
        self.assertEqual(report["metrics"]["sentences"], [1, 1])
        self.assertEqual(report["counts"].get("isolated-short-sentence", 0), 0)

    def test_qualifier_drift_locates_modality_negation_and_comparison(self):
        source = "可能不低于基线。"
        candidate = "一定高于基线。"
        with privacy_clean():
            report = check("6.5", source, candidate, {})
        self.assertEqual(report["status"], "WARN")
        self.assert_codes(report, "qualification-drift")
        self.assertTrue(any("第1句" in r.get("location", "") for r in report["findings"]))

    def test_privacy_is_called_for_both_inputs_and_hits_are_not_echoed(self):
        calls = []

        def fake_sensitive(value):
            calls.append(value)
            return value.startswith("敏")

        with patch("bridge.gates.personal_gate.is_sensitive", side_effect=fake_sensitive):
            report = check("6.2", "敏感输入", "普通候选", {})
        self.assertEqual(calls, ["敏感输入", "普通候选"])
        self.assertEqual(report["status"], "BLOCKED")
        self.assert_codes(report, "sensitive-source")
        self.assertNotIn("敏感输入", repr(report))

    def test_credential_and_local_identity_patterns_are_blocked_without_echo(self):
        credential = "配置" + "api" + "_key" + "=" + "abcd1234"
        with privacy_clean():
            report = check("6.2", "普通文本", credential, {})
        self.assertEqual(report["status"], "BLOCKED")
        self.assert_codes(report, "credential-candidate")
        self.assertNotIn("abcd1234", repr(report))

    def test_manual_facts_statistics_and_ai_unmeasured_are_separate(self):
        text = "测量值为4。"
        with privacy_clean():
            report = check("7.1", text, text, {"graphics": True})
        manual_codes = {item["code"] for item in report["findings"] if item["severity"] == "manual"}
        self.assertTrue({"manual-facts", "manual-statistics", "manual-graphics", "ai-unmeasured"}.issubset(manual_codes))
        self.assertEqual(report["metrics"]["manual_review"]["facts"], "manual")
        self.assertEqual(report["metrics"]["manual_review"]["statistics"], "manual")
        self.assertFalse(report["metrics"]["ai_measured"])
        self.assertIsNone(report["metrics"]["ai_rate"])

    def test_hard_redlines_exemptions_and_unmeasured_score(self):
        text = "第一章 定义\n正式赋能指数是该变量的名称。"
        self.assertEqual(check("6.3", text, text, {})["status"], "BLOCKED")
        result = check("6.3", text, text, {"terms": ["正式赋能指数"]})
        self.assertNotEqual(result["status"], "BLOCKED")
        with_quote = "原文为“赋能”，保留直接引文。"
        self.assertNotEqual(check("6.3", with_quote, with_quote, {})["status"], "BLOCKED")
        unverified = "A" + "I " + "检测率" + "为" + "12%"
        result = check("6.3", unverified, unverified, {"ai_report": {"valid": True}})
        self.assertFalse(result["metrics"]["ai_tested"])
        self.assert_codes(result, "ai-unverified-rate")

    def test_unicode_length_and_paragraph_boundary(self):
        text = "甲🙂\u3000乙\t\n丙"
        result = check("6.3", text, text, {})
        self.assertEqual(result["metrics"]["source_chars"], 4)
        for count, allowed in [(94, False), (95, True), (105, True), (106, False)]:
            measured = check("6.3", "甲" * 100, "乙" * count, {})
            self.assertIs(measured["metrics"]["length_soft_pass"], allowed)
        text = "结果显示甲组较快。\n结果表明乙组较慢。"
        self.assertEqual(check("2.3", text, text, {})["metrics"]["literature_lead_in_max"], 1)
        for before, after in [("至少", "至多"), ("≤", "≥"), ("未观察到", "观察到")]:
            self.assert_codes(check("6.3", before, after, {}), "qualification-drift")

    def test_input_length_guard_is_blocking_and_non_echoing(self):
        value = "甲" * 2_000_001
        with privacy_clean():
            report = check("6.2", value, value, {})
        self.assertEqual(report["status"], "BLOCKED")
        self.assert_codes(report, "input-too-long")
        self.assertNotIn(value[:100], repr(report))


if __name__ == "__main__":
    unittest.main()
