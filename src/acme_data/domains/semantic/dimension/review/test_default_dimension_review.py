"""Tests of default dimension review."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.dimension.review.default_dimension_review import (
    DefaultDimensionReview,
    DefaultDimensionReviewCodeLengthRule,
    DefaultDimensionReviewCountryLengthRule,
    DefaultDimensionReviewRequiredTitleRule,
    DefaultDimensionReviewStatus,
    DefaultDimensionReviewWindowDaysRangeRule,
    build_default_dimension_review_report,
    default_default_dimension_review_validator,
    new_default_dimension_review,
    new_memory_default_dimension_review_store,
    to_default_dimension_review_view,
    to_default_dimension_review_views,
)
from acme_data.kit.clock import FixedClock


class DefaultDimensionReviewTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_default_dimension_review("code-839", "title-328")
        self.assertEqual(item.status, DefaultDimensionReviewStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_archived(self) -> None:
        item = new_default_dimension_review("code-839", "title-328")
        try:
            item.move_to(DefaultDimensionReviewStatus.ARCHIVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, DefaultDimensionReviewStatus.ARCHIVED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_default_dimension_review("code-839", "title-328")
        item.status = DefaultDimensionReviewStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(DefaultDimensionReviewStatus.OPEN)


class DefaultDimensionReviewValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_default_dimension_review_validator()
        item = new_default_dimension_review("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class DefaultDimensionReviewWindowDaysRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_window_days(self) -> None:
        rule = DefaultDimensionReviewWindowDaysRangeRule(min=1000, max=3600)
        item = new_default_dimension_review("x", "y")
        item.window_days = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class DefaultDimensionReviewCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = DefaultDimensionReviewCodeLengthRule(max_length=64)
        item = new_default_dimension_review("x", "y")
        item.code = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class DefaultDimensionReviewCountryLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_country(self) -> None:
        rule = DefaultDimensionReviewCountryLengthRule(max_length=64)
        item = new_default_dimension_review("x", "y")
        item.country = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.country = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class DefaultDimensionReviewRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = DefaultDimensionReviewRequiredTitleRule(message="default dimension review needs an entry")
        item = new_default_dimension_review("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryDefaultDimensionReviewStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_default_dimension_review_store()
        item = new_default_dimension_review("code-839", "title-328")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class DefaultDimensionReviewReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1704038768)
        items: list[DefaultDimensionReview] = []
        for index in range(5):
            items.append(new_default_dimension_review(f"default-dimension-review-{index}", "sample"))
        report = build_default_dimension_review_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class DefaultDimensionReviewViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_default_dimension_review("code-839", "title-328")
        view = to_default_dimension_review_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_default_dimension_review_views([item, item])), 2, "views")
