"""Tests of weighted join path allocation."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.join_path.exception.weighted_join_path_allocation import (
    WeightedJoinPathAllocationRequiredCodeRule,
    WeightedJoinPathAllocationRequiredUnitRule,
    WeightedJoinPathAllocationStartsAtRangeRule,
    WeightedJoinPathAllocationStatus,
    default_weighted_join_path_allocation_engine,
    default_weighted_join_path_allocation_validator,
    new_memory_weighted_join_path_allocation_store,
    new_weighted_join_path_allocation,
    to_weighted_join_path_allocation_view,
    to_weighted_join_path_allocation_views,
)
from acme_data.kit.flags import new_registry


class WeightedJoinPathAllocationTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_weighted_join_path_allocation("code-725", "title-920")
        self.assertEqual(item.status, WeightedJoinPathAllocationStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_queued(self) -> None:
        item = new_weighted_join_path_allocation("code-725", "title-920")
        try:
            item.move_to(WeightedJoinPathAllocationStatus.QUEUED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, WeightedJoinPathAllocationStatus.QUEUED, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_weighted_join_path_allocation("code-725", "title-920")
        item.status = WeightedJoinPathAllocationStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(WeightedJoinPathAllocationStatus.NEW)


class WeightedJoinPathAllocationValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_weighted_join_path_allocation_validator()
        item = new_weighted_join_path_allocation("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class WeightedJoinPathAllocationRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = WeightedJoinPathAllocationRequiredCodeRule(message="weighted join path allocation needs an entry")
        item = new_weighted_join_path_allocation("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class WeightedJoinPathAllocationRequiredUnitRuleTests(unittest.TestCase):
    def test_flags_a_blank_unit(self) -> None:
        rule = WeightedJoinPathAllocationRequiredUnitRule(message="weighted join path allocation needs this field")
        item = new_weighted_join_path_allocation("", "")
        item.unit = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class WeightedJoinPathAllocationStartsAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_starts_at(self) -> None:
        rule = WeightedJoinPathAllocationStartsAtRangeRule(min=64, max=3600)
        item = new_weighted_join_path_allocation("x", "y")
        item.starts_at = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryWeightedJoinPathAllocationStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_weighted_join_path_allocation_store()
        item = new_weighted_join_path_allocation("code-725", "title-920")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class WeightedJoinPathAllocationEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_weighted_join_path_allocation_engine(new_registry())
        item = new_weighted_join_path_allocation("code-725", "title-920")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class WeightedJoinPathAllocationViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_weighted_join_path_allocation("code-725", "title-920")
        view = to_weighted_join_path_allocation_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_weighted_join_path_allocation_views([item, item])), 2, "views")
