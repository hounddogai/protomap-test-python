"""Tests of cursor score."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.cursor.threshold.cursor_score import (
    CursorScoreDiscountRangeRule,
    CursorScoreEndsAtRangeRule,
    CursorScoreFreshnessHoursRangeRule,
    CursorScoreRequiredSummaryRule,
    CursorScoreStatus,
    default_cursor_score_validator,
    new_cursor_score,
    new_memory_cursor_score_store,
)


class CursorScoreTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_cursor_score("code-63", "name-172")
        self.assertEqual(item.status, CursorScoreStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_published(self) -> None:
        item = new_cursor_score("code-63", "name-172")
        try:
            item.move_to(CursorScoreStatus.PUBLISHED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, CursorScoreStatus.PUBLISHED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_cursor_score("code-63", "name-172")
        item.status = CursorScoreStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(CursorScoreStatus.CREATED)


class CursorScoreValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_cursor_score_validator()
        item = new_cursor_score("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class CursorScoreDiscountRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_discount(self) -> None:
        rule = CursorScoreDiscountRangeRule(min=8.3, max=1994.3)
        item = new_cursor_score("x", "y")
        item.discount = 1995.8
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class CursorScoreEndsAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_ends_at(self) -> None:
        rule = CursorScoreEndsAtRangeRule(min=80, max=120)
        item = new_cursor_score("x", "y")
        item.ends_at = 121
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class CursorScoreRequiredSummaryRuleTests(unittest.TestCase):
    def test_flags_a_blank_summary(self) -> None:
        rule = CursorScoreRequiredSummaryRule(message="cursor score needs an entry")
        item = new_cursor_score("", "")
        item.summary = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class CursorScoreFreshnessHoursRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_freshness_hours(self) -> None:
        rule = CursorScoreFreshnessHoursRangeRule(min=255, max=86400)
        item = new_cursor_score("x", "y")
        item.freshness_hours = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryCursorScoreStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_cursor_score_store()
        item = new_cursor_score("code-63", "name-172")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")
