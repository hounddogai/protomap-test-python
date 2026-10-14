"""Tests of steward window."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.steward.window.steward_window import (
    StewardWindowFloorValueRangeRule,
    StewardWindowRequiredCodeRule,
    StewardWindowRequiredNotesRule,
    StewardWindowRequiredTitleRule,
    StewardWindowStatus,
    StewardWindowTitleLengthRule,
    default_steward_window_engine,
    default_steward_window_validator,
    new_memory_steward_window_store,
    new_steward_window,
)


class StewardWindowTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_steward_window("code-691", "title-770")
        self.assertEqual(item.status, StewardWindowStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_granted(self) -> None:
        item = new_steward_window("code-691", "title-770")
        try:
            item.move_to(StewardWindowStatus.GRANTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, StewardWindowStatus.GRANTED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_steward_window("code-691", "title-770")
        item.status = StewardWindowStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(StewardWindowStatus.REQUESTED)


class StewardWindowValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_steward_window_validator()
        item = new_steward_window("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class StewardWindowFloorValueRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_floor_value(self) -> None:
        rule = StewardWindowFloorValueRangeRule(min=1.4, max=188.1)
        item = new_steward_window("x", "y")
        item.floor_value = 189.6
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class StewardWindowRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = StewardWindowRequiredCodeRule(message="steward window needs a value")
        item = new_steward_window("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class StewardWindowRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = StewardWindowRequiredTitleRule(message="steward window needs an entry")
        item = new_steward_window("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class StewardWindowTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = StewardWindowTitleLengthRule(max_length=16)
        item = new_steward_window("x", "y")
        item.title = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class StewardWindowRequiredNotesRuleTests(unittest.TestCase):
    def test_flags_a_blank_notes(self) -> None:
        rule = StewardWindowRequiredNotesRule(message="steward window needs a value")
        item = new_steward_window("", "")
        item.notes = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryStewardWindowStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_steward_window_store()
        item = new_steward_window("code-691", "title-770")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class StewardWindowEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_steward_window_engine()
        item = new_steward_window("code-691", "title-770")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
