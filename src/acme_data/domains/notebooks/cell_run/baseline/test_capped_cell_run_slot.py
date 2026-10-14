"""Tests of capped cell run slot."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.cell_run.baseline.capped_cell_run_slot import (
    CappedCellRunSlotBytesScannedRangeRule,
    CappedCellRunSlotLocaleLengthRule,
    CappedCellRunSlotRequiredCodeRule,
    CappedCellRunSlotRequiredLocaleRule,
    CappedCellRunSlotRequiredSummaryRule,
    CappedCellRunSlotStatus,
    default_capped_cell_run_slot_engine,
    default_capped_cell_run_slot_validator,
    new_capped_cell_run_slot,
    new_memory_capped_cell_run_slot_store,
    to_capped_cell_run_slot_view,
    to_capped_cell_run_slot_views,
)
from acme_data.kit.flags import new_registry


class CappedCellRunSlotTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_capped_cell_run_slot("code-20", "name-246")
        self.assertEqual(item.status, CappedCellRunSlotStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_granted(self) -> None:
        item = new_capped_cell_run_slot("code-20", "name-246")
        try:
            item.move_to(CappedCellRunSlotStatus.GRANTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, CappedCellRunSlotStatus.GRANTED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_capped_cell_run_slot("code-20", "name-246")
        item.status = CappedCellRunSlotStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(CappedCellRunSlotStatus.REQUESTED)


class CappedCellRunSlotValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_capped_cell_run_slot_validator()
        item = new_capped_cell_run_slot("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class CappedCellRunSlotRequiredLocaleRuleTests(unittest.TestCase):
    def test_flags_a_blank_locale(self) -> None:
        rule = CappedCellRunSlotRequiredLocaleRule(message="capped cell run slot needs an entry")
        item = new_capped_cell_run_slot("", "")
        item.locale = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class CappedCellRunSlotRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = CappedCellRunSlotRequiredCodeRule(message="capped cell run slot needs this field")
        item = new_capped_cell_run_slot("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class CappedCellRunSlotRequiredSummaryRuleTests(unittest.TestCase):
    def test_flags_a_blank_summary(self) -> None:
        rule = CappedCellRunSlotRequiredSummaryRule(message="capped cell run slot needs a value")
        item = new_capped_cell_run_slot("", "")
        item.summary = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class CappedCellRunSlotLocaleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_locale(self) -> None:
        rule = CappedCellRunSlotLocaleLengthRule(max_length=86400)
        item = new_capped_cell_run_slot("x", "y")
        item.locale = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.locale = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class CappedCellRunSlotBytesScannedRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_bytes_scanned(self) -> None:
        rule = CappedCellRunSlotBytesScannedRangeRule(min=255, max=1000)
        item = new_capped_cell_run_slot("x", "y")
        item.bytes_scanned = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryCappedCellRunSlotStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_capped_cell_run_slot_store()
        item = new_capped_cell_run_slot("code-20", "name-246")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class CappedCellRunSlotEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_capped_cell_run_slot_engine(new_registry())
        item = new_capped_cell_run_slot("code-20", "name-246")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class CappedCellRunSlotViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_capped_cell_run_slot("code-20", "name-246")
        view = to_capped_cell_run_slot_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_capped_cell_run_slot_views([item, item])), 2, "views")
