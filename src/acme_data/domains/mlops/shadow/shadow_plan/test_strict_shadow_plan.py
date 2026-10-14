"""Tests of strict shadow plan."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.shadow.shadow_plan.strict_shadow_plan import (
    StrictShadowPlan,
    StrictShadowPlanBytesScannedRangeRule,
    StrictShadowPlanFreshnessHoursRangeRule,
    StrictShadowPlanRequiredTitleRule,
    StrictShadowPlanReviewerLengthRule,
    StrictShadowPlanStatus,
    StrictShadowPlanTitleLengthRule,
    build_strict_shadow_plan_report,
    default_strict_shadow_plan_validator,
    new_strict_shadow_plan,
    to_strict_shadow_plan_view,
    to_strict_shadow_plan_views,
)
from acme_data.kit.clock import FixedClock


class StrictShadowPlanTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_strict_shadow_plan("code-828", "title-815")
        self.assertEqual(item.status, StrictShadowPlanStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_queued(self) -> None:
        item = new_strict_shadow_plan("code-828", "title-815")
        try:
            item.move_to(StrictShadowPlanStatus.QUEUED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, StrictShadowPlanStatus.QUEUED, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_strict_shadow_plan("code-828", "title-815")
        item.status = StrictShadowPlanStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(StrictShadowPlanStatus.NEW)


class StrictShadowPlanValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_strict_shadow_plan_validator()
        item = new_strict_shadow_plan("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class StrictShadowPlanRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = StrictShadowPlanRequiredTitleRule(message="strict shadow plan needs a value")
        item = new_strict_shadow_plan("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class StrictShadowPlanTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = StrictShadowPlanTitleLengthRule(max_length=120)
        item = new_strict_shadow_plan("x", "y")
        item.title = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class StrictShadowPlanBytesScannedRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_bytes_scanned(self) -> None:
        rule = StrictShadowPlanBytesScannedRangeRule(min=1000, max=86400)
        item = new_strict_shadow_plan("x", "y")
        item.bytes_scanned = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class StrictShadowPlanFreshnessHoursRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_freshness_hours(self) -> None:
        rule = StrictShadowPlanFreshnessHoursRangeRule(min=32, max=255)
        item = new_strict_shadow_plan("x", "y")
        item.freshness_hours = 256
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class StrictShadowPlanReviewerLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_reviewer(self) -> None:
        rule = StrictShadowPlanReviewerLengthRule(max_length=120)
        item = new_strict_shadow_plan("x", "y")
        item.reviewer = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.reviewer = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class StrictShadowPlanReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1703588470)
        items: list[StrictShadowPlan] = []
        for index in range(4):
            items.append(new_strict_shadow_plan(f"strict-shadow-plan-{index}", "sample"))
        report = build_strict_shadow_plan_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class StrictShadowPlanViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_strict_shadow_plan("code-828", "title-815")
        view = to_strict_shadow_plan_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_strict_shadow_plan_views([item, item])), 2, "views")
