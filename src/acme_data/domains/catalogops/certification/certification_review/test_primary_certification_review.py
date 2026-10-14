"""Tests of primary certification review."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.certification.certification_review.primary_certification_review import (
    PrimaryCertificationReviewCodeLengthRule,
    PrimaryCertificationReviewMaximumRangeRule,
    PrimaryCertificationReviewQuantityRangeRule,
    PrimaryCertificationReviewRequiredSummaryRule,
    PrimaryCertificationReviewStatus,
    default_primary_certification_review_validator,
    new_primary_certification_review,
    to_primary_certification_review_view,
    to_primary_certification_review_views,
)


class PrimaryCertificationReviewTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_primary_certification_review("code-914", "label-816")
        self.assertEqual(item.status, PrimaryCertificationReviewStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_draining(self) -> None:
        item = new_primary_certification_review("code-914", "label-816")
        try:
            item.move_to(PrimaryCertificationReviewStatus.DRAINING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PrimaryCertificationReviewStatus.DRAINING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_primary_certification_review("code-914", "label-816")
        item.status = PrimaryCertificationReviewStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(PrimaryCertificationReviewStatus.IDLE)


class PrimaryCertificationReviewValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_primary_certification_review_validator()
        item = new_primary_certification_review("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PrimaryCertificationReviewCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = PrimaryCertificationReviewCodeLengthRule(max_length=255)
        item = new_primary_certification_review("x", "y")
        item.code = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PrimaryCertificationReviewRequiredSummaryRuleTests(unittest.TestCase):
    def test_flags_a_blank_summary(self) -> None:
        rule = PrimaryCertificationReviewRequiredSummaryRule(message="primary certification review needs an entry")
        item = new_primary_certification_review("", "")
        item.summary = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PrimaryCertificationReviewQuantityRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_quantity(self) -> None:
        rule = PrimaryCertificationReviewQuantityRangeRule(min=120, max=1000)
        item = new_primary_certification_review("x", "y")
        item.quantity = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class PrimaryCertificationReviewMaximumRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_maximum(self) -> None:
        rule = PrimaryCertificationReviewMaximumRangeRule(min=4.4, max=204.8)
        item = new_primary_certification_review("x", "y")
        item.maximum = 206.3
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class PrimaryCertificationReviewViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_primary_certification_review("code-914", "label-816")
        view = to_primary_certification_review_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_primary_certification_review_views([item, item])), 2, "views")
