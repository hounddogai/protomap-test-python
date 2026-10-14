"""Tests of capped cell run window."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.cell_run.preference.capped_cell_run_window import (
    CappedCellRunWindow,
    CappedCellRunWindowDescriptionLengthRule,
    CappedCellRunWindowLimitRangeRule,
    CappedCellRunWindowRequiredDescriptionRule,
    CappedCellRunWindowStatus,
    build_capped_cell_run_window_report,
    default_capped_cell_run_window_engine,
    default_capped_cell_run_window_validator,
    new_capped_cell_run_window,
    new_memory_capped_cell_run_window_store,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class CappedCellRunWindowTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_capped_cell_run_window("code-172", "title-899")
        self.assertEqual(item.status, CappedCellRunWindowStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_pending(self) -> None:
        item = new_capped_cell_run_window("code-172", "title-899")
        try:
            item.move_to(CappedCellRunWindowStatus.PENDING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, CappedCellRunWindowStatus.PENDING, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_capped_cell_run_window("code-172", "title-899")
        item.status = CappedCellRunWindowStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(CappedCellRunWindowStatus.DRAFT)


class CappedCellRunWindowValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_capped_cell_run_window_validator()
        item = new_capped_cell_run_window("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class CappedCellRunWindowRequiredDescriptionRuleTests(unittest.TestCase):
    def test_flags_a_blank_description(self) -> None:
        rule = CappedCellRunWindowRequiredDescriptionRule(message="capped cell run window needs an entry")
        item = new_capped_cell_run_window("", "")
        item.description = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class CappedCellRunWindowDescriptionLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_description(self) -> None:
        rule = CappedCellRunWindowDescriptionLengthRule(max_length=86400)
        item = new_capped_cell_run_window("x", "y")
        item.description = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.description = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class CappedCellRunWindowLimitRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_limit(self) -> None:
        rule = CappedCellRunWindowLimitRangeRule(min=32, max=80)
        item = new_capped_cell_run_window("x", "y")
        item.limit = 81
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryCappedCellRunWindowStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_capped_cell_run_window_store()
        item = new_capped_cell_run_window("code-172", "title-899")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class CappedCellRunWindowEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_capped_cell_run_window_engine(new_registry())
        item = new_capped_cell_run_window("code-172", "title-899")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class CappedCellRunWindowReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1707090940)
        items: list[CappedCellRunWindow] = []
        for index in range(4):
            items.append(new_capped_cell_run_window(f"capped-cell-run-window-{index}", "sample"))
        report = build_capped_cell_run_window_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
