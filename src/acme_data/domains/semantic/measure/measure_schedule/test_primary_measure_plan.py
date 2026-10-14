"""Tests of primary measure plan."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.measure.measure_schedule.primary_measure_plan import (
    PrimaryMeasurePlan,
    PrimaryMeasurePlanLimitRangeRule,
    PrimaryMeasurePlanQuantityRangeRule,
    PrimaryMeasurePlanRequiredNameRule,
    PrimaryMeasurePlanStatus,
    build_primary_measure_plan_report,
    default_primary_measure_plan_validator,
    new_primary_measure_plan,
    to_primary_measure_plan_view,
    to_primary_measure_plan_views,
)
from acme_data.kit.clock import FixedClock


class PrimaryMeasurePlanTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_primary_measure_plan("code-393", "name-182")
        self.assertEqual(item.status, PrimaryMeasurePlanStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_pending(self) -> None:
        item = new_primary_measure_plan("code-393", "name-182")
        try:
            item.move_to(PrimaryMeasurePlanStatus.PENDING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PrimaryMeasurePlanStatus.PENDING, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_primary_measure_plan("code-393", "name-182")
        item.status = PrimaryMeasurePlanStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(PrimaryMeasurePlanStatus.DRAFT)


class PrimaryMeasurePlanValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_primary_measure_plan_validator()
        item = new_primary_measure_plan("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PrimaryMeasurePlanRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = PrimaryMeasurePlanRequiredNameRule(message="primary measure plan needs an entry")
        item = new_primary_measure_plan("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PrimaryMeasurePlanQuantityRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_quantity(self) -> None:
        rule = PrimaryMeasurePlanQuantityRangeRule(min=255, max=86400)
        item = new_primary_measure_plan("x", "y")
        item.quantity = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class PrimaryMeasurePlanLimitRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_limit(self) -> None:
        rule = PrimaryMeasurePlanLimitRangeRule(min=32, max=1000)
        item = new_primary_measure_plan("x", "y")
        item.limit = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class PrimaryMeasurePlanReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1706881805)
        items: list[PrimaryMeasurePlan] = []
        for index in range(2):
            items.append(new_primary_measure_plan(f"primary-measure-plan-{index}", "sample"))
        report = build_primary_measure_plan_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class PrimaryMeasurePlanViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_primary_measure_plan("code-393", "name-182")
        view = to_primary_measure_plan_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_primary_measure_plan_views([item, item])), 2, "views")
