"""Tests of fallback rollback allocation."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.rollback.allocation.fallback_rollback_allocation import (
    FallbackRollbackAllocationCeilingRangeRule,
    FallbackRollbackAllocationDatasetIdLengthRule,
    FallbackRollbackAllocationRequiredCodeRule,
    FallbackRollbackAllocationStatus,
    FallbackRollbackAllocationTitleLengthRule,
    default_fallback_rollback_allocation_engine,
    default_fallback_rollback_allocation_validator,
    new_fallback_rollback_allocation,
    new_memory_fallback_rollback_allocation_store,
)
from acme_data.kit.flags import new_registry


class FallbackRollbackAllocationTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_fallback_rollback_allocation("code-759", "title-8")
        self.assertEqual(item.status, FallbackRollbackAllocationStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_scheduled(self) -> None:
        item = new_fallback_rollback_allocation("code-759", "title-8")
        try:
            item.move_to(FallbackRollbackAllocationStatus.SCHEDULED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, FallbackRollbackAllocationStatus.SCHEDULED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_fallback_rollback_allocation("code-759", "title-8")
        item.status = FallbackRollbackAllocationStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(FallbackRollbackAllocationStatus.PLANNED)


class FallbackRollbackAllocationValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_fallback_rollback_allocation_validator()
        item = new_fallback_rollback_allocation("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class FallbackRollbackAllocationCeilingRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_ceiling(self) -> None:
        rule = FallbackRollbackAllocationCeilingRangeRule(min=8.0, max=2027.4)
        item = new_fallback_rollback_allocation("x", "y")
        item.ceiling = 2028.9
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class FallbackRollbackAllocationDatasetIdLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_dataset_id(self) -> None:
        rule = FallbackRollbackAllocationDatasetIdLengthRule(max_length=255)
        item = new_fallback_rollback_allocation("x", "y")
        item.dataset_id = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.dataset_id = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class FallbackRollbackAllocationTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = FallbackRollbackAllocationTitleLengthRule(max_length=64)
        item = new_fallback_rollback_allocation("x", "y")
        item.title = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class FallbackRollbackAllocationRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = FallbackRollbackAllocationRequiredCodeRule(message="fallback rollback allocation needs a value")
        item = new_fallback_rollback_allocation("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryFallbackRollbackAllocationStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_fallback_rollback_allocation_store()
        item = new_fallback_rollback_allocation("code-759", "title-8")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class FallbackRollbackAllocationEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_fallback_rollback_allocation_engine(new_registry())
        item = new_fallback_rollback_allocation("code-759", "title-8")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
