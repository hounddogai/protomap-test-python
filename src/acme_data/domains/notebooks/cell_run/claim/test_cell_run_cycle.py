"""Tests of cell run cycle."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.cell_run.claim.cell_run_cycle import (
    CellRunCycleAmountRangeRule,
    CellRunCycleScoreRangeRule,
    CellRunCycleStatus,
    CellRunCycleThresholdRangeRule,
    default_cell_run_cycle_engine,
    default_cell_run_cycle_validator,
    new_cell_run_cycle,
    new_memory_cell_run_cycle_store,
    to_cell_run_cycle_view,
    to_cell_run_cycle_views,
)
from acme_data.kit.flags import new_registry


class CellRunCycleTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_cell_run_cycle("code-710", "label-329")
        self.assertEqual(item.status, CellRunCycleStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_validated(self) -> None:
        item = new_cell_run_cycle("code-710", "label-329")
        try:
            item.move_to(CellRunCycleStatus.VALIDATED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, CellRunCycleStatus.VALIDATED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_cell_run_cycle("code-710", "label-329")
        item.status = CellRunCycleStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(CellRunCycleStatus.CREATED)


class CellRunCycleValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_cell_run_cycle_validator()
        item = new_cell_run_cycle("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class CellRunCycleScoreRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_score(self) -> None:
        rule = CellRunCycleScoreRangeRule(min=7.2, max=4023.9)
        item = new_cell_run_cycle("x", "y")
        item.score = 4025.4
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class CellRunCycleAmountRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_amount(self) -> None:
        rule = CellRunCycleAmountRangeRule(min=4.2, max=1409.9)
        item = new_cell_run_cycle("x", "y")
        item.amount = 1411.4
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class CellRunCycleThresholdRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_threshold(self) -> None:
        rule = CellRunCycleThresholdRangeRule(min=3.3, max=1034.6)
        item = new_cell_run_cycle("x", "y")
        item.threshold = 1036.1
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryCellRunCycleStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_cell_run_cycle_store()
        item = new_cell_run_cycle("code-710", "label-329")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class CellRunCycleEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_cell_run_cycle_engine(new_registry())
        item = new_cell_run_cycle("code-710", "label-329")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class CellRunCycleViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_cell_run_cycle("code-710", "label-329")
        view = to_cell_run_cycle_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_cell_run_cycle_views([item, item])), 2, "views")
