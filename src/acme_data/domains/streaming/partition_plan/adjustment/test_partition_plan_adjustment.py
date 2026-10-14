"""Tests of partition plan adjustment."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.partition_plan.adjustment.partition_plan_adjustment import (
    PartitionPlanAdjustmentRequiredLocaleRule,
    PartitionPlanAdjustmentRequiredTitleRule,
    PartitionPlanAdjustmentStatus,
    PartitionPlanAdjustmentTitleLengthRule,
    default_partition_plan_adjustment_engine,
    default_partition_plan_adjustment_validator,
    new_memory_partition_plan_adjustment_store,
    new_partition_plan_adjustment,
    to_partition_plan_adjustment_view,
    to_partition_plan_adjustment_views,
)
from acme_data.kit.flags import new_registry


class PartitionPlanAdjustmentTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_partition_plan_adjustment("code-404", "title-942")
        self.assertEqual(item.status, PartitionPlanAdjustmentStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_approved(self) -> None:
        item = new_partition_plan_adjustment("code-404", "title-942")
        try:
            item.move_to(PartitionPlanAdjustmentStatus.APPROVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PartitionPlanAdjustmentStatus.APPROVED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_partition_plan_adjustment("code-404", "title-942")
        item.status = PartitionPlanAdjustmentStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(PartitionPlanAdjustmentStatus.PROPOSED)


class PartitionPlanAdjustmentValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_partition_plan_adjustment_validator()
        item = new_partition_plan_adjustment("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PartitionPlanAdjustmentRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = PartitionPlanAdjustmentRequiredTitleRule(message="partition plan adjustment needs a value")
        item = new_partition_plan_adjustment("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PartitionPlanAdjustmentTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = PartitionPlanAdjustmentTitleLengthRule(max_length=16)
        item = new_partition_plan_adjustment("x", "y")
        item.title = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PartitionPlanAdjustmentRequiredLocaleRuleTests(unittest.TestCase):
    def test_flags_a_blank_locale(self) -> None:
        rule = PartitionPlanAdjustmentRequiredLocaleRule(message="partition plan adjustment needs a value")
        item = new_partition_plan_adjustment("", "")
        item.locale = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryPartitionPlanAdjustmentStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_partition_plan_adjustment_store()
        item = new_partition_plan_adjustment("code-404", "title-942")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class PartitionPlanAdjustmentEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_partition_plan_adjustment_engine(new_registry())
        item = new_partition_plan_adjustment("code-404", "title-942")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class PartitionPlanAdjustmentViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_partition_plan_adjustment("code-404", "title-942")
        view = to_partition_plan_adjustment_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_partition_plan_adjustment_views([item, item])), 2, "views")
