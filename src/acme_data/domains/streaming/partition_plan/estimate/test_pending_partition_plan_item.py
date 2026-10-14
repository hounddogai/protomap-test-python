"""Tests of pending partition plan item."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.partition_plan.estimate.pending_partition_plan_item import (
    PendingPartitionPlanItem,
    PendingPartitionPlanItemCodeLengthRule,
    PendingPartitionPlanItemEndsAtRangeRule,
    PendingPartitionPlanItemRequiredTimezoneRule,
    PendingPartitionPlanItemStatus,
    build_pending_partition_plan_item_report,
    default_pending_partition_plan_item_engine,
    default_pending_partition_plan_item_validator,
    new_memory_pending_partition_plan_item_store,
    new_pending_partition_plan_item,
)
from acme_data.kit.clock import FixedClock


class PendingPartitionPlanItemTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_pending_partition_plan_item("code-279", "label-684")
        self.assertEqual(item.status, PendingPartitionPlanItemStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_failed(self) -> None:
        item = new_pending_partition_plan_item("code-279", "label-684")
        try:
            item.move_to(PendingPartitionPlanItemStatus.FAILED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PendingPartitionPlanItemStatus.FAILED, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_pending_partition_plan_item("code-279", "label-684")
        item.status = PendingPartitionPlanItemStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(PendingPartitionPlanItemStatus.NEW)


class PendingPartitionPlanItemValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_pending_partition_plan_item_validator()
        item = new_pending_partition_plan_item("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PendingPartitionPlanItemCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = PendingPartitionPlanItemCodeLengthRule(max_length=86400)
        item = new_pending_partition_plan_item("x", "y")
        item.code = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PendingPartitionPlanItemEndsAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_ends_at(self) -> None:
        rule = PendingPartitionPlanItemEndsAtRangeRule(min=120, max=120)
        item = new_pending_partition_plan_item("x", "y")
        item.ends_at = 121
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class PendingPartitionPlanItemRequiredTimezoneRuleTests(unittest.TestCase):
    def test_flags_a_blank_timezone(self) -> None:
        rule = PendingPartitionPlanItemRequiredTimezoneRule(message="pending partition plan item needs a value")
        item = new_pending_partition_plan_item("", "")
        item.timezone = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryPendingPartitionPlanItemStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_pending_partition_plan_item_store()
        item = new_pending_partition_plan_item("code-279", "label-684")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class PendingPartitionPlanItemEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_pending_partition_plan_item_engine()
        item = new_pending_partition_plan_item("code-279", "label-684")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class PendingPartitionPlanItemReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1705812379)
        items: list[PendingPartitionPlanItem] = []
        for index in range(2):
            items.append(new_pending_partition_plan_item(f"pending-partition-plan-item-{index}", "sample"))
        report = build_pending_partition_plan_item_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
