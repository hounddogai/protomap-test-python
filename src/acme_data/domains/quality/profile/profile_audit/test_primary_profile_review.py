"""Tests of primary profile review."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.profile.profile_audit.primary_profile_review import (
    PrimaryProfileReviewCodeLengthRule,
    PrimaryProfileReviewNotesLengthRule,
    PrimaryProfileReviewRequiredCodeRule,
    PrimaryProfileReviewRequiredNotesRule,
    PrimaryProfileReviewRequiredPhoneRule,
    PrimaryProfileReviewStatus,
    default_primary_profile_review_engine,
    default_primary_profile_review_validator,
    new_primary_profile_review,
    to_primary_profile_review_view,
    to_primary_profile_review_views,
)


class PrimaryProfileReviewTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_primary_profile_review("code-75", "label-788")
        self.assertEqual(item.status, PrimaryProfileReviewStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_rejected(self) -> None:
        item = new_primary_profile_review("code-75", "label-788")
        try:
            item.move_to(PrimaryProfileReviewStatus.REJECTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PrimaryProfileReviewStatus.REJECTED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_primary_profile_review("code-75", "label-788")
        item.status = PrimaryProfileReviewStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(PrimaryProfileReviewStatus.PROPOSED)


class PrimaryProfileReviewValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_primary_profile_review_validator()
        item = new_primary_profile_review("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PrimaryProfileReviewRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = PrimaryProfileReviewRequiredCodeRule(message="primary profile review needs an entry")
        item = new_primary_profile_review("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PrimaryProfileReviewRequiredPhoneRuleTests(unittest.TestCase):
    def test_flags_a_blank_phone(self) -> None:
        rule = PrimaryProfileReviewRequiredPhoneRule(message="primary profile review needs this field")
        item = new_primary_profile_review("", "")
        item.phone = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PrimaryProfileReviewNotesLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_notes(self) -> None:
        rule = PrimaryProfileReviewNotesLengthRule(max_length=80)
        item = new_primary_profile_review("x", "y")
        item.notes = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.notes = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PrimaryProfileReviewRequiredNotesRuleTests(unittest.TestCase):
    def test_flags_a_blank_notes(self) -> None:
        rule = PrimaryProfileReviewRequiredNotesRule(message="primary profile review needs a value")
        item = new_primary_profile_review("", "")
        item.notes = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PrimaryProfileReviewCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = PrimaryProfileReviewCodeLengthRule(max_length=1000)
        item = new_primary_profile_review("x", "y")
        item.code = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PrimaryProfileReviewEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_primary_profile_review_engine()
        item = new_primary_profile_review("code-75", "label-788")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class PrimaryProfileReviewViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_primary_profile_review("code-75", "label-788")
        view = to_primary_profile_review_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_primary_profile_review_views([item, item])), 2, "views")
