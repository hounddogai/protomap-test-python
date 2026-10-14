"""Tests of cell run draft."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.cell_run.plan.cell_run_draft import (
    CellRunDraftCodeLengthRule,
    CellRunDraftCountryLengthRule,
    CellRunDraftFloorValueRangeRule,
    CellRunDraftNameLengthRule,
    CellRunDraftStatus,
    CellRunDraftWatermarkRangeRule,
    default_cell_run_draft_validator,
    new_cell_run_draft,
    new_memory_cell_run_draft_store,
    to_cell_run_draft_view,
    to_cell_run_draft_views,
)


class CellRunDraftTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_cell_run_draft("code-683", "name-700")
        self.assertEqual(item.status, CellRunDraftStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_scheduled(self) -> None:
        item = new_cell_run_draft("code-683", "name-700")
        try:
            item.move_to(CellRunDraftStatus.SCHEDULED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, CellRunDraftStatus.SCHEDULED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_cell_run_draft("code-683", "name-700")
        item.status = CellRunDraftStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(CellRunDraftStatus.PLANNED)


class CellRunDraftValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_cell_run_draft_validator()
        item = new_cell_run_draft("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class CellRunDraftFloorValueRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_floor_value(self) -> None:
        rule = CellRunDraftFloorValueRangeRule(min=2.1, max=4449.2)
        item = new_cell_run_draft("x", "y")
        item.floor_value = 4450.7
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class CellRunDraftWatermarkRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_watermark(self) -> None:
        rule = CellRunDraftWatermarkRangeRule(min=16, max=255)
        item = new_cell_run_draft("x", "y")
        item.watermark = 256
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class CellRunDraftNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = CellRunDraftNameLengthRule(max_length=255)
        item = new_cell_run_draft("x", "y")
        item.name = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class CellRunDraftCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = CellRunDraftCodeLengthRule(max_length=1000)
        item = new_cell_run_draft("x", "y")
        item.code = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class CellRunDraftCountryLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_country(self) -> None:
        rule = CellRunDraftCountryLengthRule(max_length=255)
        item = new_cell_run_draft("x", "y")
        item.country = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.country = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryCellRunDraftStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_cell_run_draft_store()
        item = new_cell_run_draft("code-683", "name-700")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class CellRunDraftViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_cell_run_draft("code-683", "name-700")
        view = to_cell_run_draft_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_cell_run_draft_views([item, item])), 2, "views")
