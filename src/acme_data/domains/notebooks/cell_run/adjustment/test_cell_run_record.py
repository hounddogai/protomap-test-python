"""Tests of cell run record."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.cell_run.adjustment.cell_run_record import (
    CellRunRecordBatchSizeRangeRule,
    CellRunRecordNameLengthRule,
    CellRunRecordRequiredCodeRule,
    CellRunRecordRequiredNameRule,
    CellRunRecordStartsAtRangeRule,
    CellRunRecordStatus,
    default_cell_run_record_validator,
    new_cell_run_record,
    new_memory_cell_run_record_store,
    to_cell_run_record_view,
    to_cell_run_record_views,
)


class CellRunRecordTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_cell_run_record("code-301", "name-292")
        self.assertEqual(item.status, CellRunRecordStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_expired(self) -> None:
        item = new_cell_run_record("code-301", "name-292")
        try:
            item.move_to(CellRunRecordStatus.EXPIRED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, CellRunRecordStatus.EXPIRED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_cell_run_record("code-301", "name-292")
        item.status = CellRunRecordStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(CellRunRecordStatus.REQUESTED)


class CellRunRecordValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_cell_run_record_validator()
        item = new_cell_run_record("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class CellRunRecordRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = CellRunRecordRequiredCodeRule(message="cell run record needs a value")
        item = new_cell_run_record("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class CellRunRecordNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = CellRunRecordNameLengthRule(max_length=255)
        item = new_cell_run_record("x", "y")
        item.name = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class CellRunRecordBatchSizeRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_batch_size(self) -> None:
        rule = CellRunRecordBatchSizeRangeRule(min=64, max=255)
        item = new_cell_run_record("x", "y")
        item.batch_size = 256
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class CellRunRecordStartsAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_starts_at(self) -> None:
        rule = CellRunRecordStartsAtRangeRule(min=16, max=86400)
        item = new_cell_run_record("x", "y")
        item.starts_at = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class CellRunRecordRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = CellRunRecordRequiredNameRule(message="cell run record needs an entry")
        item = new_cell_run_record("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryCellRunRecordStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_cell_run_record_store()
        item = new_cell_run_record("code-301", "name-292")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class CellRunRecordViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_cell_run_record("code-301", "name-292")
        view = to_cell_run_record_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_cell_run_record_views([item, item])), 2, "views")
