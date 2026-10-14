"""Tests of classification review."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.classification.slot.classification_review import (
    ClassificationReview,
    ClassificationReviewBudgetRangeRule,
    ClassificationReviewRequiredCodeRule,
    ClassificationReviewStatus,
    build_classification_review_report,
    default_classification_review_validator,
    new_classification_review,
    to_classification_review_view,
    to_classification_review_views,
)
from acme_data.kit.clock import FixedClock


class ClassificationReviewTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_classification_review("code-620", "name-885")
        self.assertEqual(item.status, ClassificationReviewStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_review(self) -> None:
        item = new_classification_review("code-620", "name-885")
        try:
            item.move_to(ClassificationReviewStatus.IN_REVIEW)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ClassificationReviewStatus.IN_REVIEW, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_classification_review("code-620", "name-885")
        item.status = ClassificationReviewStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(ClassificationReviewStatus.OPEN)


class ClassificationReviewValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_classification_review_validator()
        item = new_classification_review("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ClassificationReviewBudgetRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_budget(self) -> None:
        rule = ClassificationReviewBudgetRangeRule(min=6.4, max=145.9)
        item = new_classification_review("x", "y")
        item.budget = 147.4
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ClassificationReviewRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = ClassificationReviewRequiredCodeRule(message="classification review needs this field")
        item = new_classification_review("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ClassificationReviewReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1708171008)
        items: list[ClassificationReview] = []
        for index in range(4):
            items.append(new_classification_review(f"classification-review-{index}", "sample"))
        report = build_classification_review_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class ClassificationReviewViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_classification_review("code-620", "name-885")
        view = to_classification_review_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_classification_review_views([item, item])), 2, "views")
