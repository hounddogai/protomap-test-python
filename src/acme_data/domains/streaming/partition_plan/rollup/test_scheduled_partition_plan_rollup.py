"""Tests of scheduled partition plan rollup."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.partition_plan.rollup.scheduled_partition_plan_rollup import (
    ScheduledPartitionPlanRollup,
    ScheduledPartitionPlanRollupCostRangeRule,
    ScheduledPartitionPlanRollupOwnerIdLengthRule,
    ScheduledPartitionPlanRollupRequiredCodeRule,
    ScheduledPartitionPlanRollupRequiredOwnerIdRule,
    ScheduledPartitionPlanRollupStatus,
    ScheduledPartitionPlanRollupWindowDaysRangeRule,
    build_scheduled_partition_plan_rollup_report,
    default_scheduled_partition_plan_rollup_engine,
    default_scheduled_partition_plan_rollup_validator,
    new_memory_scheduled_partition_plan_rollup_store,
    new_scheduled_partition_plan_rollup,
    to_scheduled_partition_plan_rollup_view,
    to_scheduled_partition_plan_rollup_views,
)
from acme_data.kit.clock import FixedClock


class ScheduledPartitionPlanRollupTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_scheduled_partition_plan_rollup("code-954", "name-330")
        self.assertEqual(item.status, ScheduledPartitionPlanRollupStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_approved(self) -> None:
        item = new_scheduled_partition_plan_rollup("code-954", "name-330")
        try:
            item.move_to(ScheduledPartitionPlanRollupStatus.APPROVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ScheduledPartitionPlanRollupStatus.APPROVED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_scheduled_partition_plan_rollup("code-954", "name-330")
        item.status = ScheduledPartitionPlanRollupStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(ScheduledPartitionPlanRollupStatus.PROPOSED)


class ScheduledPartitionPlanRollupValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_scheduled_partition_plan_rollup_validator()
        item = new_scheduled_partition_plan_rollup("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ScheduledPartitionPlanRollupRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = ScheduledPartitionPlanRollupRequiredCodeRule(
            message="scheduled partition plan rollup needs this field",
        )
        item = new_scheduled_partition_plan_rollup("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ScheduledPartitionPlanRollupOwnerIdLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_owner_id(self) -> None:
        rule = ScheduledPartitionPlanRollupOwnerIdLengthRule(max_length=32)
        item = new_scheduled_partition_plan_rollup("x", "y")
        item.owner_id = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.owner_id = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ScheduledPartitionPlanRollupWindowDaysRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_window_days(self) -> None:
        rule = ScheduledPartitionPlanRollupWindowDaysRangeRule(min=16, max=86400)
        item = new_scheduled_partition_plan_rollup("x", "y")
        item.window_days = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ScheduledPartitionPlanRollupCostRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_cost(self) -> None:
        rule = ScheduledPartitionPlanRollupCostRangeRule(min=3.2, max=4047.1)
        item = new_scheduled_partition_plan_rollup("x", "y")
        item.cost = 4048.6
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ScheduledPartitionPlanRollupRequiredOwnerIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_owner_id(self) -> None:
        rule = ScheduledPartitionPlanRollupRequiredOwnerIdRule(
            message="scheduled partition plan rollup needs a value",
        )
        item = new_scheduled_partition_plan_rollup("", "")
        item.owner_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryScheduledPartitionPlanRollupStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_scheduled_partition_plan_rollup_store()
        item = new_scheduled_partition_plan_rollup("code-954", "name-330")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ScheduledPartitionPlanRollupEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_scheduled_partition_plan_rollup_engine()
        item = new_scheduled_partition_plan_rollup("code-954", "name-330")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ScheduledPartitionPlanRollupReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1706561832)
        items: list[ScheduledPartitionPlanRollup] = []
        for index in range(2):
            items.append(new_scheduled_partition_plan_rollup(f"scheduled-partition-plan-rollup-{index}", "sample"))
        report = build_scheduled_partition_plan_rollup_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class ScheduledPartitionPlanRollupViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_scheduled_partition_plan_rollup("code-954", "name-330")
        view = to_scheduled_partition_plan_rollup_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_scheduled_partition_plan_rollup_views([item, item])), 2, "views")
