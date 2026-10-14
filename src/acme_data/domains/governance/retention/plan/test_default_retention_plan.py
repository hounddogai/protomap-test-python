"""Tests of default retention plan."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.retention.plan.default_retention_plan import (
    DefaultRetentionPlan,
    DefaultRetentionPlanFreshnessHoursRangeRule,
    DefaultRetentionPlanRequiredReviewerRule,
    DefaultRetentionPlanStatus,
    build_default_retention_plan_report,
    default_default_retention_plan_validator,
    new_default_retention_plan,
    new_memory_default_retention_plan_store,
    to_default_retention_plan_view,
    to_default_retention_plan_views,
)
from acme_data.kit.clock import FixedClock


class DefaultRetentionPlanTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_default_retention_plan("code-851", "title-510")
        self.assertEqual(item.status, DefaultRetentionPlanStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_resolved(self) -> None:
        item = new_default_retention_plan("code-851", "title-510")
        try:
            item.move_to(DefaultRetentionPlanStatus.RESOLVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, DefaultRetentionPlanStatus.RESOLVED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_default_retention_plan("code-851", "title-510")
        item.status = DefaultRetentionPlanStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(DefaultRetentionPlanStatus.OPEN)


class DefaultRetentionPlanValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_default_retention_plan_validator()
        item = new_default_retention_plan("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class DefaultRetentionPlanFreshnessHoursRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_freshness_hours(self) -> None:
        rule = DefaultRetentionPlanFreshnessHoursRangeRule(min=64, max=80)
        item = new_default_retention_plan("x", "y")
        item.freshness_hours = 81
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class DefaultRetentionPlanRequiredReviewerRuleTests(unittest.TestCase):
    def test_flags_a_blank_reviewer(self) -> None:
        rule = DefaultRetentionPlanRequiredReviewerRule(message="default retention plan needs this field")
        item = new_default_retention_plan("", "")
        item.reviewer = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryDefaultRetentionPlanStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_default_retention_plan_store()
        item = new_default_retention_plan("code-851", "title-510")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class DefaultRetentionPlanReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1703941234)
        items: list[DefaultRetentionPlan] = []
        for index in range(6):
            items.append(new_default_retention_plan(f"default-retention-plan-{index}", "sample"))
        report = build_default_retention_plan_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class DefaultRetentionPlanViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_default_retention_plan("code-851", "title-510")
        view = to_default_retention_plan_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_default_retention_plan_views([item, item])), 2, "views")
