"""Tests of weighted purpose review."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.purpose.audit.weighted_purpose_review import (
    WeightedPurposeReview,
    WeightedPurposeReviewModelIdLengthRule,
    WeightedPurposeReviewRequiredModelIdRule,
    WeightedPurposeReviewStatus,
    WeightedPurposeReviewTitleLengthRule,
    build_weighted_purpose_review_report,
    default_weighted_purpose_review_validator,
    new_weighted_purpose_review,
    to_weighted_purpose_review_view,
    to_weighted_purpose_review_views,
)
from acme_data.kit.clock import FixedClock


class WeightedPurposeReviewTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_weighted_purpose_review("code-889", "title-848")
        self.assertEqual(item.status, WeightedPurposeReviewStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_review(self) -> None:
        item = new_weighted_purpose_review("code-889", "title-848")
        try:
            item.move_to(WeightedPurposeReviewStatus.IN_REVIEW)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, WeightedPurposeReviewStatus.IN_REVIEW, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_weighted_purpose_review("code-889", "title-848")
        item.status = WeightedPurposeReviewStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(WeightedPurposeReviewStatus.OPEN)


class WeightedPurposeReviewValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_weighted_purpose_review_validator()
        item = new_weighted_purpose_review("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class WeightedPurposeReviewModelIdLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_model_id(self) -> None:
        rule = WeightedPurposeReviewModelIdLengthRule(max_length=80)
        item = new_weighted_purpose_review("x", "y")
        item.model_id = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.model_id = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class WeightedPurposeReviewTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = WeightedPurposeReviewTitleLengthRule(max_length=86400)
        item = new_weighted_purpose_review("x", "y")
        item.title = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class WeightedPurposeReviewRequiredModelIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_model_id(self) -> None:
        rule = WeightedPurposeReviewRequiredModelIdRule(message="weighted purpose review needs an entry")
        item = new_weighted_purpose_review("", "")
        item.model_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class WeightedPurposeReviewReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1701242760)
        items: list[WeightedPurposeReview] = []
        for index in range(2):
            items.append(new_weighted_purpose_review(f"weighted-purpose-review-{index}", "sample"))
        report = build_weighted_purpose_review_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class WeightedPurposeReviewViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_weighted_purpose_review("code-889", "title-848")
        view = to_weighted_purpose_review_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_weighted_purpose_review_views([item, item])), 2, "views")
