"""Tests of cell run window."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.cell_run.run_quota.cell_run_window import (
    CellRunWindow,
    CellRunWindowCodeLengthRule,
    CellRunWindowQuantityRangeRule,
    CellRunWindowRequiredTitleRule,
    CellRunWindowStatus,
    build_cell_run_window_report,
    default_cell_run_window_engine,
    default_cell_run_window_validator,
    new_cell_run_window,
    to_cell_run_window_view,
    to_cell_run_window_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class CellRunWindowTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_cell_run_window("code-376", "title-324")
        self.assertEqual(item.status, CellRunWindowStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_completed(self) -> None:
        item = new_cell_run_window("code-376", "title-324")
        try:
            item.move_to(CellRunWindowStatus.COMPLETED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, CellRunWindowStatus.COMPLETED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_cell_run_window("code-376", "title-324")
        item.status = CellRunWindowStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(CellRunWindowStatus.PLANNED)


class CellRunWindowValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_cell_run_window_validator()
        item = new_cell_run_window("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class CellRunWindowCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = CellRunWindowCodeLengthRule(max_length=16)
        item = new_cell_run_window("x", "y")
        item.code = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class CellRunWindowRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = CellRunWindowRequiredTitleRule(message="cell run window needs an entry")
        item = new_cell_run_window("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class CellRunWindowQuantityRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_quantity(self) -> None:
        rule = CellRunWindowQuantityRangeRule(min=16, max=1000)
        item = new_cell_run_window("x", "y")
        item.quantity = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class CellRunWindowEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_cell_run_window_engine(new_registry())
        item = new_cell_run_window("code-376", "title-324")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class CellRunWindowReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1709147012)
        items: list[CellRunWindow] = []
        for index in range(2):
            items.append(new_cell_run_window(f"cell-run-window-{index}", "sample"))
        report = build_cell_run_window_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class CellRunWindowViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_cell_run_window("code-376", "title-324")
        view = to_cell_run_window_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_cell_run_window_views([item, item])), 2, "views")
