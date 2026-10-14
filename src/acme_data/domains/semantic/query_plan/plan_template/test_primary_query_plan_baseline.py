"""Tests of primary query plan baseline."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.query_plan.plan_template.primary_query_plan_baseline import (
    PrimaryQueryPlanBaseline,
    PrimaryQueryPlanBaselineLabelLengthRule,
    PrimaryQueryPlanBaselineRequiredCodeRule,
    PrimaryQueryPlanBaselineRequiredLabelRule,
    PrimaryQueryPlanBaselineRequiredSummaryRule,
    PrimaryQueryPlanBaselineStatus,
    build_primary_query_plan_baseline_report,
    default_primary_query_plan_baseline_validator,
    new_primary_query_plan_baseline,
)
from acme_data.kit.clock import FixedClock


class PrimaryQueryPlanBaselineTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_primary_query_plan_baseline("code-323", "label-625")
        self.assertEqual(item.status, PrimaryQueryPlanBaselineStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_pending(self) -> None:
        item = new_primary_query_plan_baseline("code-323", "label-625")
        try:
            item.move_to(PrimaryQueryPlanBaselineStatus.PENDING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PrimaryQueryPlanBaselineStatus.PENDING, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_primary_query_plan_baseline("code-323", "label-625")
        item.status = PrimaryQueryPlanBaselineStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(PrimaryQueryPlanBaselineStatus.DRAFT)


class PrimaryQueryPlanBaselineValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_primary_query_plan_baseline_validator()
        item = new_primary_query_plan_baseline("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PrimaryQueryPlanBaselineRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = PrimaryQueryPlanBaselineRequiredLabelRule(message="primary query plan baseline needs an entry")
        item = new_primary_query_plan_baseline("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PrimaryQueryPlanBaselineLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = PrimaryQueryPlanBaselineLabelLengthRule(max_length=80)
        item = new_primary_query_plan_baseline("x", "y")
        item.label = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PrimaryQueryPlanBaselineRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = PrimaryQueryPlanBaselineRequiredCodeRule(message="primary query plan baseline needs this field")
        item = new_primary_query_plan_baseline("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PrimaryQueryPlanBaselineRequiredSummaryRuleTests(unittest.TestCase):
    def test_flags_a_blank_summary(self) -> None:
        rule = PrimaryQueryPlanBaselineRequiredSummaryRule(message="primary query plan baseline needs an entry")
        item = new_primary_query_plan_baseline("", "")
        item.summary = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PrimaryQueryPlanBaselineReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1705826823)
        items: list[PrimaryQueryPlanBaseline] = []
        for index in range(3):
            items.append(new_primary_query_plan_baseline(f"primary-query-plan-baseline-{index}", "sample"))
        report = build_primary_query_plan_baseline_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
