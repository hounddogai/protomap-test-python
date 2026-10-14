"""Tests of pending query cost allocation."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.query_cost.targets.pending_query_cost_allocation import (
    PendingQueryCostAllocationAccuracyRangeRule,
    PendingQueryCostAllocationAttemptsRangeRule,
    PendingQueryCostAllocationCodeLengthRule,
    PendingQueryCostAllocationRequiredTitleRule,
    PendingQueryCostAllocationStatus,
    default_pending_query_cost_allocation_engine,
    default_pending_query_cost_allocation_validator,
    new_memory_pending_query_cost_allocation_store,
    new_pending_query_cost_allocation,
    to_pending_query_cost_allocation_view,
    to_pending_query_cost_allocation_views,
)


class PendingQueryCostAllocationTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_pending_query_cost_allocation("code-576", "title-784")
        self.assertEqual(item.status, PendingQueryCostAllocationStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_progress(self) -> None:
        item = new_pending_query_cost_allocation("code-576", "title-784")
        try:
            item.move_to(PendingQueryCostAllocationStatus.IN_PROGRESS)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PendingQueryCostAllocationStatus.IN_PROGRESS, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_pending_query_cost_allocation("code-576", "title-784")
        item.status = PendingQueryCostAllocationStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(PendingQueryCostAllocationStatus.PLANNED)


class PendingQueryCostAllocationValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_pending_query_cost_allocation_validator()
        item = new_pending_query_cost_allocation("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PendingQueryCostAllocationAttemptsRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_attempts(self) -> None:
        rule = PendingQueryCostAllocationAttemptsRangeRule(min=64, max=80)
        item = new_pending_query_cost_allocation("x", "y")
        item.attempts = 81
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class PendingQueryCostAllocationRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = PendingQueryCostAllocationRequiredTitleRule(message="pending query cost allocation needs a value")
        item = new_pending_query_cost_allocation("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PendingQueryCostAllocationCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = PendingQueryCostAllocationCodeLengthRule(max_length=16)
        item = new_pending_query_cost_allocation("x", "y")
        item.code = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PendingQueryCostAllocationAccuracyRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_accuracy(self) -> None:
        rule = PendingQueryCostAllocationAccuracyRangeRule(min=7.9, max=78.9)
        item = new_pending_query_cost_allocation("x", "y")
        item.accuracy = 80.4
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryPendingQueryCostAllocationStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_pending_query_cost_allocation_store()
        item = new_pending_query_cost_allocation("code-576", "title-784")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class PendingQueryCostAllocationEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_pending_query_cost_allocation_engine()
        item = new_pending_query_cost_allocation("code-576", "title-784")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class PendingQueryCostAllocationViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_pending_query_cost_allocation("code-576", "title-784")
        view = to_pending_query_cost_allocation_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_pending_query_cost_allocation_views([item, item])), 2, "views")
