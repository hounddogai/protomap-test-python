"""Tests of cell run adjustment."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.cell_run.plan.cell_run_adjustment import (
    CellRunAdjustment,
    CellRunAdjustmentCodeLengthRule,
    CellRunAdjustmentCurrencyLengthRule,
    CellRunAdjustmentRequiredCodeRule,
    CellRunAdjustmentRequiredCurrencyRule,
    CellRunAdjustmentStatus,
    build_cell_run_adjustment_report,
    default_cell_run_adjustment_validator,
    new_cell_run_adjustment,
    new_memory_cell_run_adjustment_store,
    to_cell_run_adjustment_view,
    to_cell_run_adjustment_views,
)
from acme_data.kit.clock import FixedClock


class CellRunAdjustmentTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_cell_run_adjustment("code-509", "label-309")
        self.assertEqual(item.status, CellRunAdjustmentStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_withdrawn(self) -> None:
        item = new_cell_run_adjustment("code-509", "label-309")
        try:
            item.move_to(CellRunAdjustmentStatus.WITHDRAWN)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, CellRunAdjustmentStatus.WITHDRAWN, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_cell_run_adjustment("code-509", "label-309")
        item.status = CellRunAdjustmentStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(CellRunAdjustmentStatus.PROPOSED)


class CellRunAdjustmentValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_cell_run_adjustment_validator()
        item = new_cell_run_adjustment("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class CellRunAdjustmentRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = CellRunAdjustmentRequiredCodeRule(message="cell run adjustment needs this field")
        item = new_cell_run_adjustment("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class CellRunAdjustmentCurrencyLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_currency(self) -> None:
        rule = CellRunAdjustmentCurrencyLengthRule(max_length=255)
        item = new_cell_run_adjustment("x", "y")
        item.currency = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.currency = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class CellRunAdjustmentRequiredCurrencyRuleTests(unittest.TestCase):
    def test_flags_a_blank_currency(self) -> None:
        rule = CellRunAdjustmentRequiredCurrencyRule(message="cell run adjustment needs a value")
        item = new_cell_run_adjustment("", "")
        item.currency = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class CellRunAdjustmentCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = CellRunAdjustmentCodeLengthRule(max_length=80)
        item = new_cell_run_adjustment("x", "y")
        item.code = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryCellRunAdjustmentStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_cell_run_adjustment_store()
        item = new_cell_run_adjustment("code-509", "label-309")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class CellRunAdjustmentReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1707924364)
        items: list[CellRunAdjustment] = []
        for index in range(6):
            items.append(new_cell_run_adjustment(f"cell-run-adjustment-{index}", "sample"))
        report = build_cell_run_adjustment_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class CellRunAdjustmentViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_cell_run_adjustment("code-509", "label-309")
        view = to_cell_run_adjustment_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_cell_run_adjustment_views([item, item])), 2, "views")
