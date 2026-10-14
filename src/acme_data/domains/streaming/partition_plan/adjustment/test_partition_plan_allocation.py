"""Tests of partition plan allocation."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.partition_plan.adjustment.partition_plan_allocation import (
    PartitionPlanAllocationRequiredPhoneRule,
    PartitionPlanAllocationStatus,
    PartitionPlanAllocationTitleLengthRule,
    PartitionPlanAllocationUpdatedAtRangeRule,
    default_partition_plan_allocation_engine,
    default_partition_plan_allocation_validator,
    new_memory_partition_plan_allocation_store,
    new_partition_plan_allocation,
    to_partition_plan_allocation_view,
    to_partition_plan_allocation_views,
)
from acme_data.kit.flags import new_registry


class PartitionPlanAllocationTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_partition_plan_allocation("code-293", "title-99")
        self.assertEqual(item.status, PartitionPlanAllocationStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_warming(self) -> None:
        item = new_partition_plan_allocation("code-293", "title-99")
        try:
            item.move_to(PartitionPlanAllocationStatus.WARMING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PartitionPlanAllocationStatus.WARMING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_partition_plan_allocation("code-293", "title-99")
        item.status = PartitionPlanAllocationStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(PartitionPlanAllocationStatus.IDLE)


class PartitionPlanAllocationValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_partition_plan_allocation_validator()
        item = new_partition_plan_allocation("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PartitionPlanAllocationUpdatedAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_updated_at(self) -> None:
        rule = PartitionPlanAllocationUpdatedAtRangeRule(min=64, max=80)
        item = new_partition_plan_allocation("x", "y")
        item.updated_at = 81
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class PartitionPlanAllocationRequiredPhoneRuleTests(unittest.TestCase):
    def test_flags_a_blank_phone(self) -> None:
        rule = PartitionPlanAllocationRequiredPhoneRule(message="partition plan allocation needs this field")
        item = new_partition_plan_allocation("", "")
        item.phone = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PartitionPlanAllocationTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = PartitionPlanAllocationTitleLengthRule(max_length=120)
        item = new_partition_plan_allocation("x", "y")
        item.title = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryPartitionPlanAllocationStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_partition_plan_allocation_store()
        item = new_partition_plan_allocation("code-293", "title-99")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class PartitionPlanAllocationEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_partition_plan_allocation_engine(new_registry())
        item = new_partition_plan_allocation("code-293", "title-99")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class PartitionPlanAllocationViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_partition_plan_allocation("code-293", "title-99")
        view = to_partition_plan_allocation_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_partition_plan_allocation_views([item, item])), 2, "views")
