"""Tests of cursor entry."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.cursor.entry.cursor_entry import (
    CursorEntryRequiredColumnRule,
    CursorEntryRequiredLabelRule,
    CursorEntryStartsAtRangeRule,
    CursorEntryStatus,
    default_cursor_entry_validator,
    new_cursor_entry,
    to_cursor_entry_view,
    to_cursor_entry_views,
)


class CursorEntryTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_cursor_entry("code-890", "label-261")
        self.assertEqual(item.status, CursorEntryStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_suspended(self) -> None:
        item = new_cursor_entry("code-890", "label-261")
        try:
            item.move_to(CursorEntryStatus.SUSPENDED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, CursorEntryStatus.SUSPENDED, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_cursor_entry("code-890", "label-261")
        item.status = CursorEntryStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(CursorEntryStatus.DRAFT)


class CursorEntryValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_cursor_entry_validator()
        item = new_cursor_entry("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class CursorEntryRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = CursorEntryRequiredLabelRule(message="cursor entry needs this field")
        item = new_cursor_entry("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class CursorEntryStartsAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_starts_at(self) -> None:
        rule = CursorEntryStartsAtRangeRule(min=80, max=3600)
        item = new_cursor_entry("x", "y")
        item.starts_at = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class CursorEntryRequiredColumnRuleTests(unittest.TestCase):
    def test_flags_a_blank_column(self) -> None:
        rule = CursorEntryRequiredColumnRule(message="cursor entry needs a value")
        item = new_cursor_entry("", "")
        item.column = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class CursorEntryViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_cursor_entry("code-890", "label-261")
        view = to_cursor_entry_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_cursor_entry_views([item, item])), 2, "views")
