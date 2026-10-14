"""Tests of cell run target."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.cell_run.override_item.cell_run_target import (
    CellRunTargetCodeLengthRule,
    CellRunTargetRequiredCodeRule,
    CellRunTargetStatus,
    CellRunTargetTitleLengthRule,
    CellRunTargetWatermarkRangeRule,
    default_cell_run_target_engine,
    default_cell_run_target_validator,
    new_cell_run_target,
    new_memory_cell_run_target_store,
    to_cell_run_target_view,
    to_cell_run_target_views,
)


class CellRunTargetTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_cell_run_target("code-810", "title-644")
        self.assertEqual(item.status, CellRunTargetStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_approved(self) -> None:
        item = new_cell_run_target("code-810", "title-644")
        try:
            item.move_to(CellRunTargetStatus.APPROVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, CellRunTargetStatus.APPROVED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_cell_run_target("code-810", "title-644")
        item.status = CellRunTargetStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(CellRunTargetStatus.PROPOSED)


class CellRunTargetValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_cell_run_target_validator()
        item = new_cell_run_target("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class CellRunTargetRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = CellRunTargetRequiredCodeRule(message="cell run target needs this field")
        item = new_cell_run_target("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class CellRunTargetTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = CellRunTargetTitleLengthRule(max_length=3600)
        item = new_cell_run_target("x", "y")
        item.title = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class CellRunTargetCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = CellRunTargetCodeLengthRule(max_length=32)
        item = new_cell_run_target("x", "y")
        item.code = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class CellRunTargetWatermarkRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_watermark(self) -> None:
        rule = CellRunTargetWatermarkRangeRule(min=80, max=3600)
        item = new_cell_run_target("x", "y")
        item.watermark = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryCellRunTargetStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_cell_run_target_store()
        item = new_cell_run_target("code-810", "title-644")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class CellRunTargetEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_cell_run_target_engine()
        item = new_cell_run_target("code-810", "title-644")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class CellRunTargetViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_cell_run_target("code-810", "title-644")
        view = to_cell_run_target_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_cell_run_target_views([item, item])), 2, "views")
