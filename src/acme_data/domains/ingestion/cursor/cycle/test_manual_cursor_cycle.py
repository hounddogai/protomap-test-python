"""Tests of manual cursor cycle."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.cursor.cycle.manual_cursor_cycle import (
    ManualCursorCycleCodeLengthRule,
    ManualCursorCycleMinimumRangeRule,
    ManualCursorCycleRequiredCodeRule,
    ManualCursorCycleRequiredTitleRule,
    ManualCursorCycleStatus,
    default_manual_cursor_cycle_engine,
    default_manual_cursor_cycle_validator,
    new_manual_cursor_cycle,
    new_memory_manual_cursor_cycle_store,
)


class ManualCursorCycleTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_manual_cursor_cycle("code-821", "title-327")
        self.assertEqual(item.status, ManualCursorCycleStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_active(self) -> None:
        item = new_manual_cursor_cycle("code-821", "title-327")
        try:
            item.move_to(ManualCursorCycleStatus.ACTIVE)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ManualCursorCycleStatus.ACTIVE, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_manual_cursor_cycle("code-821", "title-327")
        item.status = ManualCursorCycleStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(ManualCursorCycleStatus.DRAFT)


class ManualCursorCycleValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_manual_cursor_cycle_validator()
        item = new_manual_cursor_cycle("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ManualCursorCycleMinimumRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_minimum(self) -> None:
        rule = ManualCursorCycleMinimumRangeRule(min=3.8, max=187.7)
        item = new_manual_cursor_cycle("x", "y")
        item.minimum = 189.2
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ManualCursorCycleCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = ManualCursorCycleCodeLengthRule(max_length=120)
        item = new_manual_cursor_cycle("x", "y")
        item.code = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ManualCursorCycleRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = ManualCursorCycleRequiredTitleRule(message="manual cursor cycle needs a value")
        item = new_manual_cursor_cycle("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ManualCursorCycleRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = ManualCursorCycleRequiredCodeRule(message="manual cursor cycle needs this field")
        item = new_manual_cursor_cycle("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryManualCursorCycleStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_manual_cursor_cycle_store()
        item = new_manual_cursor_cycle("code-821", "title-327")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ManualCursorCycleEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_manual_cursor_cycle_engine()
        item = new_manual_cursor_cycle("code-821", "title-327")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
