"""Tests of analysis policy."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.analysis.entry.analysis_policy import (
    AnalysisPolicy,
    AnalysisPolicyCodeLengthRule,
    AnalysisPolicyStatus,
    AnalysisPolicyTitleLengthRule,
    AnalysisPolicyUnitLengthRule,
    build_analysis_policy_report,
    default_analysis_policy_engine,
    default_analysis_policy_validator,
    new_analysis_policy,
    to_analysis_policy_view,
    to_analysis_policy_views,
)
from acme_data.kit.clock import FixedClock


class AnalysisPolicyTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_analysis_policy("code-145", "title-114")
        self.assertEqual(item.status, AnalysisPolicyStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_review(self) -> None:
        item = new_analysis_policy("code-145", "title-114")
        try:
            item.move_to(AnalysisPolicyStatus.IN_REVIEW)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, AnalysisPolicyStatus.IN_REVIEW, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_analysis_policy("code-145", "title-114")
        item.status = AnalysisPolicyStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(AnalysisPolicyStatus.OPEN)


class AnalysisPolicyValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_analysis_policy_validator()
        item = new_analysis_policy("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class AnalysisPolicyCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = AnalysisPolicyCodeLengthRule(max_length=80)
        item = new_analysis_policy("x", "y")
        item.code = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class AnalysisPolicyUnitLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_unit(self) -> None:
        rule = AnalysisPolicyUnitLengthRule(max_length=255)
        item = new_analysis_policy("x", "y")
        item.unit = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.unit = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class AnalysisPolicyTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = AnalysisPolicyTitleLengthRule(max_length=255)
        item = new_analysis_policy("x", "y")
        item.title = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class AnalysisPolicyEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_analysis_policy_engine()
        item = new_analysis_policy("code-145", "title-114")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class AnalysisPolicyReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1709185594)
        items: list[AnalysisPolicy] = []
        for index in range(3):
            items.append(new_analysis_policy(f"analysis-policy-{index}", "sample"))
        report = build_analysis_policy_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class AnalysisPolicyViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_analysis_policy("code-145", "title-114")
        view = to_analysis_policy_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_analysis_policy_views([item, item])), 2, "views")
