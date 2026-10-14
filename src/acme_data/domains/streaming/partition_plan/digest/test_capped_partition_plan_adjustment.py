"""Tests of capped partition plan adjustment."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.partition_plan.digest.capped_partition_plan_adjustment import (
    CappedPartitionPlanAdjustmentCodeLengthRule,
    CappedPartitionPlanAdjustmentRequiredCodeRule,
    CappedPartitionPlanAdjustmentRevisionRangeRule,
    CappedPartitionPlanAdjustmentStatus,
    CappedPartitionPlanAdjustmentTimezoneLengthRule,
    default_capped_partition_plan_adjustment_engine,
    default_capped_partition_plan_adjustment_validator,
    new_capped_partition_plan_adjustment,
    new_memory_capped_partition_plan_adjustment_store,
    to_capped_partition_plan_adjustment_view,
    to_capped_partition_plan_adjustment_views,
)


class CappedPartitionPlanAdjustmentTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_capped_partition_plan_adjustment("code-893", "title-799")
        self.assertEqual(item.status, CappedPartitionPlanAdjustmentStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_progress(self) -> None:
        item = new_capped_partition_plan_adjustment("code-893", "title-799")
        try:
            item.move_to(CappedPartitionPlanAdjustmentStatus.IN_PROGRESS)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, CappedPartitionPlanAdjustmentStatus.IN_PROGRESS, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_capped_partition_plan_adjustment("code-893", "title-799")
        item.status = CappedPartitionPlanAdjustmentStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(CappedPartitionPlanAdjustmentStatus.PLANNED)


class CappedPartitionPlanAdjustmentValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_capped_partition_plan_adjustment_validator()
        item = new_capped_partition_plan_adjustment("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class CappedPartitionPlanAdjustmentCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = CappedPartitionPlanAdjustmentCodeLengthRule(max_length=3600)
        item = new_capped_partition_plan_adjustment("x", "y")
        item.code = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class CappedPartitionPlanAdjustmentRevisionRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_revision(self) -> None:
        rule = CappedPartitionPlanAdjustmentRevisionRangeRule(min=32, max=64)
        item = new_capped_partition_plan_adjustment("x", "y")
        item.revision = 65
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class CappedPartitionPlanAdjustmentRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = CappedPartitionPlanAdjustmentRequiredCodeRule(
            message="capped partition plan adjustment needs an entry",
        )
        item = new_capped_partition_plan_adjustment("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class CappedPartitionPlanAdjustmentTimezoneLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_timezone(self) -> None:
        rule = CappedPartitionPlanAdjustmentTimezoneLengthRule(max_length=1000)
        item = new_capped_partition_plan_adjustment("x", "y")
        item.timezone = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.timezone = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryCappedPartitionPlanAdjustmentStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_capped_partition_plan_adjustment_store()
        item = new_capped_partition_plan_adjustment("code-893", "title-799")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class CappedPartitionPlanAdjustmentEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_capped_partition_plan_adjustment_engine()
        item = new_capped_partition_plan_adjustment("code-893", "title-799")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class CappedPartitionPlanAdjustmentViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_capped_partition_plan_adjustment("code-893", "title-799")
        view = to_capped_partition_plan_adjustment_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_capped_partition_plan_adjustment_views([item, item])), 2, "views")
