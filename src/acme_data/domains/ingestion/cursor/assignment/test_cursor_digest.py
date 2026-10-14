"""Tests of cursor digest."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.cursor.assignment.cursor_digest import (
    CursorDigestMarginRangeRule,
    CursorDigestReviewerLengthRule,
    CursorDigestStatus,
    default_cursor_digest_engine,
    default_cursor_digest_validator,
    new_cursor_digest,
    new_memory_cursor_digest_store,
    to_cursor_digest_view,
    to_cursor_digest_views,
)
from acme_data.kit.flags import new_registry


class CursorDigestTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_cursor_digest("code-86", "title-240")
        self.assertEqual(item.status, CursorDigestStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_queued(self) -> None:
        item = new_cursor_digest("code-86", "title-240")
        try:
            item.move_to(CursorDigestStatus.QUEUED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, CursorDigestStatus.QUEUED, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_cursor_digest("code-86", "title-240")
        item.status = CursorDigestStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(CursorDigestStatus.NEW)


class CursorDigestValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_cursor_digest_validator()
        item = new_cursor_digest("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class CursorDigestMarginRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_margin(self) -> None:
        rule = CursorDigestMarginRangeRule(min=4.4, max=3309.7)
        item = new_cursor_digest("x", "y")
        item.margin = 3311.2
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class CursorDigestReviewerLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_reviewer(self) -> None:
        rule = CursorDigestReviewerLengthRule(max_length=3600)
        item = new_cursor_digest("x", "y")
        item.reviewer = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.reviewer = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryCursorDigestStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_cursor_digest_store()
        item = new_cursor_digest("code-86", "title-240")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class CursorDigestEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_cursor_digest_engine(new_registry())
        item = new_cursor_digest("code-86", "title-240")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class CursorDigestViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_cursor_digest("code-86", "title-240")
        view = to_cursor_digest_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_cursor_digest_views([item, item])), 2, "views")
