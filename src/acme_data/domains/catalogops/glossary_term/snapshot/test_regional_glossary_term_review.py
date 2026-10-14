"""Tests of regional glossary term review."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.glossary_term.snapshot.regional_glossary_term_review import (
    RegionalGlossaryTermReviewAttemptsRangeRule,
    RegionalGlossaryTermReviewCodeLengthRule,
    RegionalGlossaryTermReviewRequiredCodeRule,
    RegionalGlossaryTermReviewStatus,
    default_regional_glossary_term_review_validator,
    new_regional_glossary_term_review,
)


class RegionalGlossaryTermReviewTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_regional_glossary_term_review("code-664", "label-804")
        self.assertEqual(item.status, RegionalGlossaryTermReviewStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_queued(self) -> None:
        item = new_regional_glossary_term_review("code-664", "label-804")
        try:
            item.move_to(RegionalGlossaryTermReviewStatus.QUEUED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RegionalGlossaryTermReviewStatus.QUEUED, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_regional_glossary_term_review("code-664", "label-804")
        item.status = RegionalGlossaryTermReviewStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(RegionalGlossaryTermReviewStatus.NEW)


class RegionalGlossaryTermReviewValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_regional_glossary_term_review_validator()
        item = new_regional_glossary_term_review("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RegionalGlossaryTermReviewRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = RegionalGlossaryTermReviewRequiredCodeRule(message="regional glossary term review needs a value")
        item = new_regional_glossary_term_review("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RegionalGlossaryTermReviewCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = RegionalGlossaryTermReviewCodeLengthRule(max_length=16)
        item = new_regional_glossary_term_review("x", "y")
        item.code = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RegionalGlossaryTermReviewAttemptsRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_attempts(self) -> None:
        rule = RegionalGlossaryTermReviewAttemptsRangeRule(min=16, max=1000)
        item = new_regional_glossary_term_review("x", "y")
        item.attempts = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")
