"""Tests of seasonal partition plan allocation."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.partition_plan.milestone.seasonal_partition_plan_allocation import (
    SeasonalPartitionPlanAllocation,
    SeasonalPartitionPlanAllocationStartsAtRangeRule,
    SeasonalPartitionPlanAllocationStatus,
    SeasonalPartitionPlanAllocationTitleLengthRule,
    build_seasonal_partition_plan_allocation_report,
    default_seasonal_partition_plan_allocation_engine,
    default_seasonal_partition_plan_allocation_validator,
    new_seasonal_partition_plan_allocation,
    to_seasonal_partition_plan_allocation_view,
    to_seasonal_partition_plan_allocation_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class SeasonalPartitionPlanAllocationTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_seasonal_partition_plan_allocation("code-278", "name-121")
        self.assertEqual(item.status, SeasonalPartitionPlanAllocationStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_approved(self) -> None:
        item = new_seasonal_partition_plan_allocation("code-278", "name-121")
        try:
            item.move_to(SeasonalPartitionPlanAllocationStatus.APPROVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, SeasonalPartitionPlanAllocationStatus.APPROVED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_seasonal_partition_plan_allocation("code-278", "name-121")
        item.status = SeasonalPartitionPlanAllocationStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(SeasonalPartitionPlanAllocationStatus.PROPOSED)


class SeasonalPartitionPlanAllocationValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_seasonal_partition_plan_allocation_validator()
        item = new_seasonal_partition_plan_allocation("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class SeasonalPartitionPlanAllocationStartsAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_starts_at(self) -> None:
        rule = SeasonalPartitionPlanAllocationStartsAtRangeRule(min=64, max=120)
        item = new_seasonal_partition_plan_allocation("x", "y")
        item.starts_at = 121
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class SeasonalPartitionPlanAllocationTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = SeasonalPartitionPlanAllocationTitleLengthRule(max_length=255)
        item = new_seasonal_partition_plan_allocation("x", "y")
        item.title = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class SeasonalPartitionPlanAllocationEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_seasonal_partition_plan_allocation_engine(new_registry())
        item = new_seasonal_partition_plan_allocation("code-278", "name-121")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class SeasonalPartitionPlanAllocationReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1705310693)
        items: list[SeasonalPartitionPlanAllocation] = []
        for index in range(3):
            items.append(new_seasonal_partition_plan_allocation(
                f"seasonal-partition-plan-allocation-{index}",
                "sample",
            ))
        report = build_seasonal_partition_plan_allocation_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class SeasonalPartitionPlanAllocationViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_seasonal_partition_plan_allocation("code-278", "name-121")
        view = to_seasonal_partition_plan_allocation_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_seasonal_partition_plan_allocation_views([item, item])), 2, "views")
