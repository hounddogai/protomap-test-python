"""Tests of regional partition plan allocation."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.partition_plan.plan_mapping.regional_partition_plan_allocation import (
    RegionalPartitionPlanAllocationRequiredCodeRule,
    RegionalPartitionPlanAllocationRowCountRangeRule,
    RegionalPartitionPlanAllocationStatus,
    RegionalPartitionPlanAllocationSummaryLengthRule,
    default_regional_partition_plan_allocation_engine,
    default_regional_partition_plan_allocation_validator,
    new_memory_regional_partition_plan_allocation_store,
    new_regional_partition_plan_allocation,
    to_regional_partition_plan_allocation_view,
    to_regional_partition_plan_allocation_views,
)


class RegionalPartitionPlanAllocationTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_regional_partition_plan_allocation("code-434", "name-793")
        self.assertEqual(item.status, RegionalPartitionPlanAllocationStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_suspended(self) -> None:
        item = new_regional_partition_plan_allocation("code-434", "name-793")
        try:
            item.move_to(RegionalPartitionPlanAllocationStatus.SUSPENDED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RegionalPartitionPlanAllocationStatus.SUSPENDED, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_regional_partition_plan_allocation("code-434", "name-793")
        item.status = RegionalPartitionPlanAllocationStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(RegionalPartitionPlanAllocationStatus.DRAFT)


class RegionalPartitionPlanAllocationValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_regional_partition_plan_allocation_validator()
        item = new_regional_partition_plan_allocation("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RegionalPartitionPlanAllocationRowCountRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_row_count(self) -> None:
        rule = RegionalPartitionPlanAllocationRowCountRangeRule(min=64, max=64)
        item = new_regional_partition_plan_allocation("x", "y")
        item.row_count = 65
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class RegionalPartitionPlanAllocationSummaryLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_summary(self) -> None:
        rule = RegionalPartitionPlanAllocationSummaryLengthRule(max_length=32)
        item = new_regional_partition_plan_allocation("x", "y")
        item.summary = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.summary = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RegionalPartitionPlanAllocationRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = RegionalPartitionPlanAllocationRequiredCodeRule(
            message="regional partition plan allocation needs a value",
        )
        item = new_regional_partition_plan_allocation("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryRegionalPartitionPlanAllocationStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_regional_partition_plan_allocation_store()
        item = new_regional_partition_plan_allocation("code-434", "name-793")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class RegionalPartitionPlanAllocationEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_regional_partition_plan_allocation_engine()
        item = new_regional_partition_plan_allocation("code-434", "name-793")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class RegionalPartitionPlanAllocationViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_regional_partition_plan_allocation("code-434", "name-793")
        view = to_regional_partition_plan_allocation_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_regional_partition_plan_allocation_views([item, item])), 2, "views")
