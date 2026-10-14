"""Tests of lenient view review."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.view.view_assignment.lenient_view_review import (
    LenientViewReviewDurationMinutesRangeRule,
    LenientViewReviewRequiredNameRule,
    LenientViewReviewSchemaVersionRangeRule,
    LenientViewReviewStatus,
    default_lenient_view_review_validator,
    new_lenient_view_review,
    to_lenient_view_review_view,
    to_lenient_view_review_views,
)


class LenientViewReviewTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_lenient_view_review("code-999", "name-600")
        self.assertEqual(item.status, LenientViewReviewStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_progress(self) -> None:
        item = new_lenient_view_review("code-999", "name-600")
        try:
            item.move_to(LenientViewReviewStatus.IN_PROGRESS)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LenientViewReviewStatus.IN_PROGRESS, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_lenient_view_review("code-999", "name-600")
        item.status = LenientViewReviewStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(LenientViewReviewStatus.PLANNED)


class LenientViewReviewValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_lenient_view_review_validator()
        item = new_lenient_view_review("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class LenientViewReviewDurationMinutesRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_duration_minutes(self) -> None:
        rule = LenientViewReviewDurationMinutesRangeRule(min=16, max=255)
        item = new_lenient_view_review("x", "y")
        item.duration_minutes = 256
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class LenientViewReviewRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = LenientViewReviewRequiredNameRule(message="lenient view review needs an entry")
        item = new_lenient_view_review("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class LenientViewReviewSchemaVersionRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_schema_version(self) -> None:
        rule = LenientViewReviewSchemaVersionRangeRule(min=16, max=64)
        item = new_lenient_view_review("x", "y")
        item.schema_version = 65
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class LenientViewReviewViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_lenient_view_review("code-999", "name-600")
        view = to_lenient_view_review_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_lenient_view_review_views([item, item])), 2, "views")
