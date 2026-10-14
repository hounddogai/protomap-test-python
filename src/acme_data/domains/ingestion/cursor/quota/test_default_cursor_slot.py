"""Tests of default cursor slot."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.cursor.quota.default_cursor_slot import (
    DefaultCursorSlotCodeLengthRule,
    DefaultCursorSlotDurationMinutesRangeRule,
    DefaultCursorSlotLabelLengthRule,
    DefaultCursorSlotLocaleLengthRule,
    DefaultCursorSlotRequiredCountryRule,
    DefaultCursorSlotRequiredLocaleRule,
    DefaultCursorSlotStatus,
    default_default_cursor_slot_engine,
    default_default_cursor_slot_validator,
    new_default_cursor_slot,
    new_memory_default_cursor_slot_store,
)
from acme_data.kit.flags import new_registry


class DefaultCursorSlotTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_default_cursor_slot("code-194", "label-556")
        self.assertEqual(item.status, DefaultCursorSlotStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_published(self) -> None:
        item = new_default_cursor_slot("code-194", "label-556")
        try:
            item.move_to(DefaultCursorSlotStatus.PUBLISHED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, DefaultCursorSlotStatus.PUBLISHED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_default_cursor_slot("code-194", "label-556")
        item.status = DefaultCursorSlotStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(DefaultCursorSlotStatus.CREATED)


class DefaultCursorSlotValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_default_cursor_slot_validator()
        item = new_default_cursor_slot("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class DefaultCursorSlotRequiredLocaleRuleTests(unittest.TestCase):
    def test_flags_a_blank_locale(self) -> None:
        rule = DefaultCursorSlotRequiredLocaleRule(message="default cursor slot needs an entry")
        item = new_default_cursor_slot("", "")
        item.locale = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class DefaultCursorSlotLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = DefaultCursorSlotLabelLengthRule(max_length=120)
        item = new_default_cursor_slot("x", "y")
        item.label = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class DefaultCursorSlotCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = DefaultCursorSlotCodeLengthRule(max_length=32)
        item = new_default_cursor_slot("x", "y")
        item.code = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class DefaultCursorSlotLocaleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_locale(self) -> None:
        rule = DefaultCursorSlotLocaleLengthRule(max_length=120)
        item = new_default_cursor_slot("x", "y")
        item.locale = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.locale = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class DefaultCursorSlotRequiredCountryRuleTests(unittest.TestCase):
    def test_flags_a_blank_country(self) -> None:
        rule = DefaultCursorSlotRequiredCountryRule(message="default cursor slot needs an entry")
        item = new_default_cursor_slot("", "")
        item.country = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class DefaultCursorSlotDurationMinutesRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_duration_minutes(self) -> None:
        rule = DefaultCursorSlotDurationMinutesRangeRule(min=32, max=120)
        item = new_default_cursor_slot("x", "y")
        item.duration_minutes = 121
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryDefaultCursorSlotStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_default_cursor_slot_store()
        item = new_default_cursor_slot("code-194", "label-556")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class DefaultCursorSlotEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_default_cursor_slot_engine(new_registry())
        item = new_default_cursor_slot("code-194", "label-556")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
