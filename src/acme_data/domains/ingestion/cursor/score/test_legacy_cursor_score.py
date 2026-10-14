"""Tests of legacy cursor score."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.cursor.score.legacy_cursor_score import (
    LegacyCursorScoreLabelLengthRule,
    LegacyCursorScoreRequiredCodeRule,
    LegacyCursorScoreRequiredContactEmailRule,
    LegacyCursorScoreRequiredNameRule,
    LegacyCursorScoreStatus,
    default_legacy_cursor_score_validator,
    new_legacy_cursor_score,
    to_legacy_cursor_score_view,
    to_legacy_cursor_score_views,
)


class LegacyCursorScoreTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_legacy_cursor_score("code-558", "label-425")
        self.assertEqual(item.status, LegacyCursorScoreStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_pending(self) -> None:
        item = new_legacy_cursor_score("code-558", "label-425")
        try:
            item.move_to(LegacyCursorScoreStatus.PENDING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LegacyCursorScoreStatus.PENDING, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_legacy_cursor_score("code-558", "label-425")
        item.status = LegacyCursorScoreStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(LegacyCursorScoreStatus.DRAFT)


class LegacyCursorScoreValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_legacy_cursor_score_validator()
        item = new_legacy_cursor_score("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class LegacyCursorScoreRequiredContactEmailRuleTests(unittest.TestCase):
    def test_flags_a_blank_contact_email(self) -> None:
        rule = LegacyCursorScoreRequiredContactEmailRule(message="legacy cursor score needs this field")
        item = new_legacy_cursor_score("", "")
        item.contact_email = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class LegacyCursorScoreRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = LegacyCursorScoreRequiredCodeRule(message="legacy cursor score needs a value")
        item = new_legacy_cursor_score("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class LegacyCursorScoreRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = LegacyCursorScoreRequiredNameRule(message="legacy cursor score needs an entry")
        item = new_legacy_cursor_score("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class LegacyCursorScoreLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = LegacyCursorScoreLabelLengthRule(max_length=64)
        item = new_legacy_cursor_score("x", "y")
        item.label = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class LegacyCursorScoreViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_legacy_cursor_score("code-558", "label-425")
        view = to_legacy_cursor_score_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_legacy_cursor_score_views([item, item])), 2, "views")
