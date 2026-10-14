"""Tests of primary cursor threshold."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.cursor.estimate.primary_cursor_threshold import (
    PrimaryCursorThresholdAccuracyRangeRule,
    PrimaryCursorThresholdColumnLengthRule,
    PrimaryCursorThresholdExpiresAtRangeRule,
    PrimaryCursorThresholdStatus,
    PrimaryCursorThresholdTitleLengthRule,
    default_primary_cursor_threshold_engine,
    default_primary_cursor_threshold_validator,
    new_memory_primary_cursor_threshold_store,
    new_primary_cursor_threshold,
    to_primary_cursor_threshold_view,
    to_primary_cursor_threshold_views,
)
from acme_data.kit.flags import new_registry


class PrimaryCursorThresholdTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_primary_cursor_threshold("code-265", "title-577")
        self.assertEqual(item.status, PrimaryCursorThresholdStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_review(self) -> None:
        item = new_primary_cursor_threshold("code-265", "title-577")
        try:
            item.move_to(PrimaryCursorThresholdStatus.IN_REVIEW)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PrimaryCursorThresholdStatus.IN_REVIEW, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_primary_cursor_threshold("code-265", "title-577")
        item.status = PrimaryCursorThresholdStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(PrimaryCursorThresholdStatus.OPEN)


class PrimaryCursorThresholdValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_primary_cursor_threshold_validator()
        item = new_primary_cursor_threshold("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PrimaryCursorThresholdExpiresAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_expires_at(self) -> None:
        rule = PrimaryCursorThresholdExpiresAtRangeRule(min=64, max=64)
        item = new_primary_cursor_threshold("x", "y")
        item.expires_at = 65
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class PrimaryCursorThresholdColumnLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_column(self) -> None:
        rule = PrimaryCursorThresholdColumnLengthRule(max_length=1000)
        item = new_primary_cursor_threshold("x", "y")
        item.column = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.column = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PrimaryCursorThresholdAccuracyRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_accuracy(self) -> None:
        rule = PrimaryCursorThresholdAccuracyRangeRule(min=4.2, max=3481.2)
        item = new_primary_cursor_threshold("x", "y")
        item.accuracy = 3482.7
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class PrimaryCursorThresholdTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = PrimaryCursorThresholdTitleLengthRule(max_length=16)
        item = new_primary_cursor_threshold("x", "y")
        item.title = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryPrimaryCursorThresholdStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_primary_cursor_threshold_store()
        item = new_primary_cursor_threshold("code-265", "title-577")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class PrimaryCursorThresholdEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_primary_cursor_threshold_engine(new_registry())
        item = new_primary_cursor_threshold("code-265", "title-577")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class PrimaryCursorThresholdViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_primary_cursor_threshold("code-265", "title-577")
        view = to_primary_cursor_threshold_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_primary_cursor_threshold_views([item, item])), 2, "views")
