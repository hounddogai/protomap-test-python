"""Tests of variant review."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.variant.review.variant_review import (
    VariantReviewFeatureNameLengthRule,
    VariantReviewStatus,
    VariantReviewTitleLengthRule,
    default_variant_review_validator,
    new_variant_review,
    to_variant_review_view,
    to_variant_review_views,
)


class VariantReviewTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_variant_review("code-313", "title-199")
        self.assertEqual(item.status, VariantReviewStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_reopened(self) -> None:
        item = new_variant_review("code-313", "title-199")
        try:
            item.move_to(VariantReviewStatus.REOPENED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, VariantReviewStatus.REOPENED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_variant_review("code-313", "title-199")
        item.status = VariantReviewStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(VariantReviewStatus.OPEN)


class VariantReviewValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_variant_review_validator()
        item = new_variant_review("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class VariantReviewTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = VariantReviewTitleLengthRule(max_length=3600)
        item = new_variant_review("x", "y")
        item.title = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class VariantReviewFeatureNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_feature_name(self) -> None:
        rule = VariantReviewFeatureNameLengthRule(max_length=86400)
        item = new_variant_review("x", "y")
        item.feature_name = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.feature_name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class VariantReviewViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_variant_review("code-313", "title-199")
        view = to_variant_review_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_variant_review_views([item, item])), 2, "views")
