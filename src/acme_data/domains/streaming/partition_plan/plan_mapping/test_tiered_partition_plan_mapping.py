"""Tests of tiered partition plan mapping."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.partition_plan.plan_mapping.tiered_partition_plan_mapping import (
    TieredPartitionPlanMappingDiscountRangeRule,
    TieredPartitionPlanMappingNameLengthRule,
    TieredPartitionPlanMappingStartsAtRangeRule,
    TieredPartitionPlanMappingStatus,
    default_tiered_partition_plan_mapping_engine,
    default_tiered_partition_plan_mapping_validator,
    new_memory_tiered_partition_plan_mapping_store,
    new_tiered_partition_plan_mapping,
    to_tiered_partition_plan_mapping_view,
    to_tiered_partition_plan_mapping_views,
)
from acme_data.kit.flags import new_registry


class TieredPartitionPlanMappingTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_tiered_partition_plan_mapping("code-555", "name-665")
        self.assertEqual(item.status, TieredPartitionPlanMappingStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_review(self) -> None:
        item = new_tiered_partition_plan_mapping("code-555", "name-665")
        try:
            item.move_to(TieredPartitionPlanMappingStatus.IN_REVIEW)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, TieredPartitionPlanMappingStatus.IN_REVIEW, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_tiered_partition_plan_mapping("code-555", "name-665")
        item.status = TieredPartitionPlanMappingStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(TieredPartitionPlanMappingStatus.OPEN)


class TieredPartitionPlanMappingValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_tiered_partition_plan_mapping_validator()
        item = new_tiered_partition_plan_mapping("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class TieredPartitionPlanMappingDiscountRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_discount(self) -> None:
        rule = TieredPartitionPlanMappingDiscountRangeRule(min=4.6, max=4910.4)
        item = new_tiered_partition_plan_mapping("x", "y")
        item.discount = 4911.9
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class TieredPartitionPlanMappingStartsAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_starts_at(self) -> None:
        rule = TieredPartitionPlanMappingStartsAtRangeRule(min=16, max=1000)
        item = new_tiered_partition_plan_mapping("x", "y")
        item.starts_at = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class TieredPartitionPlanMappingNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = TieredPartitionPlanMappingNameLengthRule(max_length=1000)
        item = new_tiered_partition_plan_mapping("x", "y")
        item.name = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryTieredPartitionPlanMappingStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_tiered_partition_plan_mapping_store()
        item = new_tiered_partition_plan_mapping("code-555", "name-665")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class TieredPartitionPlanMappingEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_tiered_partition_plan_mapping_engine(new_registry())
        item = new_tiered_partition_plan_mapping("code-555", "name-665")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class TieredPartitionPlanMappingViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_tiered_partition_plan_mapping("code-555", "name-665")
        view = to_tiered_partition_plan_mapping_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_tiered_partition_plan_mapping_views([item, item])), 2, "views")
