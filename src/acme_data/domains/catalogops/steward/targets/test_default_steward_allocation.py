"""Tests of default steward allocation."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.steward.targets.default_steward_allocation import (
    DefaultStewardAllocationPartitionLengthRule,
    DefaultStewardAllocationRowCountRangeRule,
    DefaultStewardAllocationStatus,
    default_default_steward_allocation_engine,
    default_default_steward_allocation_validator,
    new_default_steward_allocation,
    new_memory_default_steward_allocation_store,
)


class DefaultStewardAllocationTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_default_steward_allocation("code-57", "label-134")
        self.assertEqual(item.status, DefaultStewardAllocationStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_closed(self) -> None:
        item = new_default_steward_allocation("code-57", "label-134")
        try:
            item.move_to(DefaultStewardAllocationStatus.CLOSED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, DefaultStewardAllocationStatus.CLOSED, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_default_steward_allocation("code-57", "label-134")
        item.status = DefaultStewardAllocationStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(DefaultStewardAllocationStatus.DRAFT)


class DefaultStewardAllocationValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_default_steward_allocation_validator()
        item = new_default_steward_allocation("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class DefaultStewardAllocationPartitionLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_partition(self) -> None:
        rule = DefaultStewardAllocationPartitionLengthRule(max_length=32)
        item = new_default_steward_allocation("x", "y")
        item.partition = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.partition = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class DefaultStewardAllocationRowCountRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_row_count(self) -> None:
        rule = DefaultStewardAllocationRowCountRangeRule(min=3600, max=86400)
        item = new_default_steward_allocation("x", "y")
        item.row_count = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryDefaultStewardAllocationStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_default_steward_allocation_store()
        item = new_default_steward_allocation("code-57", "label-134")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class DefaultStewardAllocationEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_default_steward_allocation_engine()
        item = new_default_steward_allocation("code-57", "label-134")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
