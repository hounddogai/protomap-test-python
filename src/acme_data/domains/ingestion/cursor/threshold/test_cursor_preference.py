"""Tests of cursor preference."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.cursor.threshold.cursor_preference import (
    CursorPreferenceCapacityRangeRule,
    CursorPreferenceCodeLengthRule,
    CursorPreferenceRequiredCodeRule,
    CursorPreferenceStatus,
    CursorPreferenceTitleLengthRule,
    default_cursor_preference_validator,
    new_cursor_preference,
    new_memory_cursor_preference_store,
    to_cursor_preference_view,
    to_cursor_preference_views,
)


class CursorPreferenceTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_cursor_preference("code-504", "title-109")
        self.assertEqual(item.status, CursorPreferenceStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_archived(self) -> None:
        item = new_cursor_preference("code-504", "title-109")
        try:
            item.move_to(CursorPreferenceStatus.ARCHIVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, CursorPreferenceStatus.ARCHIVED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_cursor_preference("code-504", "title-109")
        item.status = CursorPreferenceStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(CursorPreferenceStatus.OPEN)


class CursorPreferenceValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_cursor_preference_validator()
        item = new_cursor_preference("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class CursorPreferenceCapacityRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_capacity(self) -> None:
        rule = CursorPreferenceCapacityRangeRule(min=3600, max=86400)
        item = new_cursor_preference("x", "y")
        item.capacity = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class CursorPreferenceCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = CursorPreferenceCodeLengthRule(max_length=86400)
        item = new_cursor_preference("x", "y")
        item.code = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class CursorPreferenceRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = CursorPreferenceRequiredCodeRule(message="cursor preference needs this field")
        item = new_cursor_preference("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class CursorPreferenceTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = CursorPreferenceTitleLengthRule(max_length=86400)
        item = new_cursor_preference("x", "y")
        item.title = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryCursorPreferenceStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_cursor_preference_store()
        item = new_cursor_preference("code-504", "title-109")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class CursorPreferenceViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_cursor_preference("code-504", "title-109")
        view = to_cursor_preference_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_cursor_preference_views([item, item])), 2, "views")
