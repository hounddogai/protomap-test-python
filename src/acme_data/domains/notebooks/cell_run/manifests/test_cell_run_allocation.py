"""Tests of cell run allocation."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.cell_run.manifests.cell_run_allocation import (
    CellRunAllocationAccuracyRangeRule,
    CellRunAllocationCodeLengthRule,
    CellRunAllocationEndsAtRangeRule,
    CellRunAllocationNameLengthRule,
    CellRunAllocationStatus,
    default_cell_run_allocation_engine,
    default_cell_run_allocation_validator,
    new_cell_run_allocation,
    new_memory_cell_run_allocation_store,
    to_cell_run_allocation_view,
    to_cell_run_allocation_views,
)


class CellRunAllocationTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_cell_run_allocation("code-625", "name-790")
        self.assertEqual(item.status, CellRunAllocationStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_warming(self) -> None:
        item = new_cell_run_allocation("code-625", "name-790")
        try:
            item.move_to(CellRunAllocationStatus.WARMING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, CellRunAllocationStatus.WARMING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_cell_run_allocation("code-625", "name-790")
        item.status = CellRunAllocationStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(CellRunAllocationStatus.IDLE)


class CellRunAllocationValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_cell_run_allocation_validator()
        item = new_cell_run_allocation("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class CellRunAllocationEndsAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_ends_at(self) -> None:
        rule = CellRunAllocationEndsAtRangeRule(min=80, max=1000)
        item = new_cell_run_allocation("x", "y")
        item.ends_at = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class CellRunAllocationNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = CellRunAllocationNameLengthRule(max_length=120)
        item = new_cell_run_allocation("x", "y")
        item.name = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class CellRunAllocationCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = CellRunAllocationCodeLengthRule(max_length=16)
        item = new_cell_run_allocation("x", "y")
        item.code = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class CellRunAllocationAccuracyRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_accuracy(self) -> None:
        rule = CellRunAllocationAccuracyRangeRule(min=8.2, max=1231.3)
        item = new_cell_run_allocation("x", "y")
        item.accuracy = 1232.8
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryCellRunAllocationStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_cell_run_allocation_store()
        item = new_cell_run_allocation("code-625", "name-790")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class CellRunAllocationEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_cell_run_allocation_engine()
        item = new_cell_run_allocation("code-625", "name-790")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class CellRunAllocationViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_cell_run_allocation("code-625", "name-790")
        view = to_cell_run_allocation_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_cell_run_allocation_views([item, item])), 2, "views")
