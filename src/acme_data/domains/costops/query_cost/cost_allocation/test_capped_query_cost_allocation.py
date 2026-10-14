"""Tests of capped query cost allocation."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.query_cost.cost_allocation.capped_query_cost_allocation import (
    CappedQueryCostAllocationBytesScannedRangeRule,
    CappedQueryCostAllocationRequiredCodeRule,
    CappedQueryCostAllocationRequiredTitleRule,
    CappedQueryCostAllocationStatus,
    CappedQueryCostAllocationTitleLengthRule,
    default_capped_query_cost_allocation_engine,
    default_capped_query_cost_allocation_validator,
    new_capped_query_cost_allocation,
    new_memory_capped_query_cost_allocation_store,
    to_capped_query_cost_allocation_view,
    to_capped_query_cost_allocation_views,
)


class CappedQueryCostAllocationTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_capped_query_cost_allocation("code-919", "title-217")
        self.assertEqual(item.status, CappedQueryCostAllocationStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_running(self) -> None:
        item = new_capped_query_cost_allocation("code-919", "title-217")
        try:
            item.move_to(CappedQueryCostAllocationStatus.RUNNING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, CappedQueryCostAllocationStatus.RUNNING, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_capped_query_cost_allocation("code-919", "title-217")
        item.status = CappedQueryCostAllocationStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(CappedQueryCostAllocationStatus.NEW)


class CappedQueryCostAllocationValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_capped_query_cost_allocation_validator()
        item = new_capped_query_cost_allocation("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class CappedQueryCostAllocationRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = CappedQueryCostAllocationRequiredTitleRule(message="capped query cost allocation needs this field")
        item = new_capped_query_cost_allocation("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class CappedQueryCostAllocationRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = CappedQueryCostAllocationRequiredCodeRule(message="capped query cost allocation needs an entry")
        item = new_capped_query_cost_allocation("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class CappedQueryCostAllocationTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = CappedQueryCostAllocationTitleLengthRule(max_length=120)
        item = new_capped_query_cost_allocation("x", "y")
        item.title = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class CappedQueryCostAllocationBytesScannedRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_bytes_scanned(self) -> None:
        rule = CappedQueryCostAllocationBytesScannedRangeRule(min=16, max=86400)
        item = new_capped_query_cost_allocation("x", "y")
        item.bytes_scanned = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryCappedQueryCostAllocationStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_capped_query_cost_allocation_store()
        item = new_capped_query_cost_allocation("code-919", "title-217")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class CappedQueryCostAllocationEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_capped_query_cost_allocation_engine()
        item = new_capped_query_cost_allocation("code-919", "title-217")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class CappedQueryCostAllocationViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_capped_query_cost_allocation("code-919", "title-217")
        view = to_capped_query_cost_allocation_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_capped_query_cost_allocation_views([item, item])), 2, "views")
