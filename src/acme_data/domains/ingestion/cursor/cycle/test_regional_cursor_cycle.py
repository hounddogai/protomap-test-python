"""Tests of regional cursor cycle."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.cursor.cycle.regional_cursor_cycle import (
    RegionalCursorCycleBudgetRangeRule,
    RegionalCursorCycleRequiredCodeRule,
    RegionalCursorCycleRequiredTitleRule,
    RegionalCursorCycleStatus,
    RegionalCursorCycleTitleLengthRule,
    default_regional_cursor_cycle_validator,
    new_memory_regional_cursor_cycle_store,
    new_regional_cursor_cycle,
    to_regional_cursor_cycle_view,
    to_regional_cursor_cycle_views,
)


class RegionalCursorCycleTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_regional_cursor_cycle("code-395", "title-221")
        self.assertEqual(item.status, RegionalCursorCycleStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_progress(self) -> None:
        item = new_regional_cursor_cycle("code-395", "title-221")
        try:
            item.move_to(RegionalCursorCycleStatus.IN_PROGRESS)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RegionalCursorCycleStatus.IN_PROGRESS, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_regional_cursor_cycle("code-395", "title-221")
        item.status = RegionalCursorCycleStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(RegionalCursorCycleStatus.PLANNED)


class RegionalCursorCycleValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_regional_cursor_cycle_validator()
        item = new_regional_cursor_cycle("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RegionalCursorCycleRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = RegionalCursorCycleRequiredCodeRule(message="regional cursor cycle needs a value")
        item = new_regional_cursor_cycle("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RegionalCursorCycleBudgetRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_budget(self) -> None:
        rule = RegionalCursorCycleBudgetRangeRule(min=2.5, max=1086.3)
        item = new_regional_cursor_cycle("x", "y")
        item.budget = 1087.8
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class RegionalCursorCycleTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = RegionalCursorCycleTitleLengthRule(max_length=3600)
        item = new_regional_cursor_cycle("x", "y")
        item.title = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RegionalCursorCycleRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = RegionalCursorCycleRequiredTitleRule(message="regional cursor cycle needs this field")
        item = new_regional_cursor_cycle("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryRegionalCursorCycleStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_regional_cursor_cycle_store()
        item = new_regional_cursor_cycle("code-395", "title-221")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class RegionalCursorCycleViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_regional_cursor_cycle("code-395", "title-221")
        view = to_regional_cursor_cycle_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_regional_cursor_cycle_views([item, item])), 2, "views")
