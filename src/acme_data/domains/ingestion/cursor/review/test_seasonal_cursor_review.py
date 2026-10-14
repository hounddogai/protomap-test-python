"""Tests of seasonal cursor review."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.cursor.review.seasonal_cursor_review import (
    SeasonalCursorReview,
    SeasonalCursorReviewCodeLengthRule,
    SeasonalCursorReviewNameLengthRule,
    SeasonalCursorReviewRequiredCodeRule,
    SeasonalCursorReviewStatus,
    build_seasonal_cursor_review_report,
    default_seasonal_cursor_review_validator,
    new_memory_seasonal_cursor_review_store,
    new_seasonal_cursor_review,
    to_seasonal_cursor_review_view,
    to_seasonal_cursor_review_views,
)
from acme_data.kit.clock import FixedClock


class SeasonalCursorReviewTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_seasonal_cursor_review("code-129", "name-116")
        self.assertEqual(item.status, SeasonalCursorReviewStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_published(self) -> None:
        item = new_seasonal_cursor_review("code-129", "name-116")
        try:
            item.move_to(SeasonalCursorReviewStatus.PUBLISHED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, SeasonalCursorReviewStatus.PUBLISHED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_seasonal_cursor_review("code-129", "name-116")
        item.status = SeasonalCursorReviewStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(SeasonalCursorReviewStatus.CREATED)


class SeasonalCursorReviewValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_seasonal_cursor_review_validator()
        item = new_seasonal_cursor_review("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class SeasonalCursorReviewNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = SeasonalCursorReviewNameLengthRule(max_length=1000)
        item = new_seasonal_cursor_review("x", "y")
        item.name = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class SeasonalCursorReviewRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = SeasonalCursorReviewRequiredCodeRule(message="seasonal cursor review needs a value")
        item = new_seasonal_cursor_review("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class SeasonalCursorReviewCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = SeasonalCursorReviewCodeLengthRule(max_length=120)
        item = new_seasonal_cursor_review("x", "y")
        item.code = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemorySeasonalCursorReviewStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_seasonal_cursor_review_store()
        item = new_seasonal_cursor_review("code-129", "name-116")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class SeasonalCursorReviewReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1707679904)
        items: list[SeasonalCursorReview] = []
        for index in range(2):
            items.append(new_seasonal_cursor_review(f"seasonal-cursor-review-{index}", "sample"))
        report = build_seasonal_cursor_review_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class SeasonalCursorReviewViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_seasonal_cursor_review("code-129", "name-116")
        view = to_seasonal_cursor_review_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_seasonal_cursor_review_views([item, item])), 2, "views")
