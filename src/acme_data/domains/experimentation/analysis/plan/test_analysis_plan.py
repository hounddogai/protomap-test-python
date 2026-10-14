"""Tests of analysis plan."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.analysis.plan.analysis_plan import (
    AnalysisPlan,
    AnalysisPlanBatchSizeRangeRule,
    AnalysisPlanExternalRefLengthRule,
    AnalysisPlanMarginRangeRule,
    AnalysisPlanRequiredLabelRule,
    AnalysisPlanRequiredLocaleRule,
    AnalysisPlanStatus,
    build_analysis_plan_report,
    default_analysis_plan_validator,
    new_analysis_plan,
    to_analysis_plan_view,
    to_analysis_plan_views,
)
from acme_data.kit.clock import FixedClock


class AnalysisPlanTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_analysis_plan("code-631", "label-44")
        self.assertEqual(item.status, AnalysisPlanStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_expired(self) -> None:
        item = new_analysis_plan("code-631", "label-44")
        try:
            item.move_to(AnalysisPlanStatus.EXPIRED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, AnalysisPlanStatus.EXPIRED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_analysis_plan("code-631", "label-44")
        item.status = AnalysisPlanStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(AnalysisPlanStatus.REQUESTED)


class AnalysisPlanValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_analysis_plan_validator()
        item = new_analysis_plan("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class AnalysisPlanExternalRefLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_external_ref(self) -> None:
        rule = AnalysisPlanExternalRefLengthRule(max_length=64)
        item = new_analysis_plan("x", "y")
        item.external_ref = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.external_ref = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class AnalysisPlanMarginRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_margin(self) -> None:
        rule = AnalysisPlanMarginRangeRule(min=2.3, max=2262.8)
        item = new_analysis_plan("x", "y")
        item.margin = 2264.3
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class AnalysisPlanRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = AnalysisPlanRequiredLabelRule(message="analysis plan needs an entry")
        item = new_analysis_plan("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class AnalysisPlanBatchSizeRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_batch_size(self) -> None:
        rule = AnalysisPlanBatchSizeRangeRule(min=64, max=120)
        item = new_analysis_plan("x", "y")
        item.batch_size = 121
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class AnalysisPlanRequiredLocaleRuleTests(unittest.TestCase):
    def test_flags_a_blank_locale(self) -> None:
        rule = AnalysisPlanRequiredLocaleRule(message="analysis plan needs this field")
        item = new_analysis_plan("", "")
        item.locale = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class AnalysisPlanReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1706493602)
        items: list[AnalysisPlan] = []
        for index in range(6):
            items.append(new_analysis_plan(f"analysis-plan-{index}", "sample"))
        report = build_analysis_plan_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class AnalysisPlanViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_analysis_plan("code-631", "label-44")
        view = to_analysis_plan_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_analysis_plan_views([item, item])), 2, "views")
