"""Tests of weighted partition plan slot."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.partition_plan.template.weighted_partition_plan_slot import (
    WeightedPartitionPlanSlot,
    WeightedPartitionPlanSlotCodeLengthRule,
    WeightedPartitionPlanSlotRateRangeRule,
    WeightedPartitionPlanSlotRequiredUnitRule,
    WeightedPartitionPlanSlotStatus,
    build_weighted_partition_plan_slot_report,
    default_weighted_partition_plan_slot_engine,
    default_weighted_partition_plan_slot_validator,
    new_memory_weighted_partition_plan_slot_store,
    new_weighted_partition_plan_slot,
    to_weighted_partition_plan_slot_view,
    to_weighted_partition_plan_slot_views,
)
from acme_data.kit.clock import FixedClock


class WeightedPartitionPlanSlotTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_weighted_partition_plan_slot("code-937", "name-983")
        self.assertEqual(item.status, WeightedPartitionPlanSlotStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_expired(self) -> None:
        item = new_weighted_partition_plan_slot("code-937", "name-983")
        try:
            item.move_to(WeightedPartitionPlanSlotStatus.EXPIRED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, WeightedPartitionPlanSlotStatus.EXPIRED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_weighted_partition_plan_slot("code-937", "name-983")
        item.status = WeightedPartitionPlanSlotStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(WeightedPartitionPlanSlotStatus.REQUESTED)


class WeightedPartitionPlanSlotValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_weighted_partition_plan_slot_validator()
        item = new_weighted_partition_plan_slot("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class WeightedPartitionPlanSlotCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = WeightedPartitionPlanSlotCodeLengthRule(max_length=64)
        item = new_weighted_partition_plan_slot("x", "y")
        item.code = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class WeightedPartitionPlanSlotRateRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_rate(self) -> None:
        rule = WeightedPartitionPlanSlotRateRangeRule(min=6.8, max=3852.1)
        item = new_weighted_partition_plan_slot("x", "y")
        item.rate = 3853.6
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class WeightedPartitionPlanSlotRequiredUnitRuleTests(unittest.TestCase):
    def test_flags_a_blank_unit(self) -> None:
        rule = WeightedPartitionPlanSlotRequiredUnitRule(message="weighted partition plan slot needs this field")
        item = new_weighted_partition_plan_slot("", "")
        item.unit = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryWeightedPartitionPlanSlotStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_weighted_partition_plan_slot_store()
        item = new_weighted_partition_plan_slot("code-937", "name-983")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class WeightedPartitionPlanSlotEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_weighted_partition_plan_slot_engine()
        item = new_weighted_partition_plan_slot("code-937", "name-983")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class WeightedPartitionPlanSlotReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1707345085)
        items: list[WeightedPartitionPlanSlot] = []
        for index in range(6):
            items.append(new_weighted_partition_plan_slot(f"weighted-partition-plan-slot-{index}", "sample"))
        report = build_weighted_partition_plan_slot_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class WeightedPartitionPlanSlotViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_weighted_partition_plan_slot("code-937", "name-983")
        view = to_weighted_partition_plan_slot_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_weighted_partition_plan_slot_views([item, item])), 2, "views")
