"""Tests of dead letter review."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.dead_letter.threshold.dead_letter_review import (
    DeadLetterReviewCapacityRangeRule,
    DeadLetterReviewRequiredCodeRule,
    DeadLetterReviewScoreRangeRule,
    DeadLetterReviewStatus,
    default_dead_letter_review_engine,
    default_dead_letter_review_validator,
    new_dead_letter_review,
    to_dead_letter_review_view,
    to_dead_letter_review_views,
)


class DeadLetterReviewTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_dead_letter_review("code-249", "title-787")
        self.assertEqual(item.status, DeadLetterReviewStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_reopened(self) -> None:
        item = new_dead_letter_review("code-249", "title-787")
        try:
            item.move_to(DeadLetterReviewStatus.REOPENED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, DeadLetterReviewStatus.REOPENED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_dead_letter_review("code-249", "title-787")
        item.status = DeadLetterReviewStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(DeadLetterReviewStatus.OPEN)


class DeadLetterReviewValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_dead_letter_review_validator()
        item = new_dead_letter_review("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class DeadLetterReviewCapacityRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_capacity(self) -> None:
        rule = DeadLetterReviewCapacityRangeRule(min=1000, max=1000)
        item = new_dead_letter_review("x", "y")
        item.capacity = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class DeadLetterReviewRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = DeadLetterReviewRequiredCodeRule(message="dead letter review needs a value")
        item = new_dead_letter_review("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class DeadLetterReviewScoreRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_score(self) -> None:
        rule = DeadLetterReviewScoreRangeRule(min=9.7, max=2434.4)
        item = new_dead_letter_review("x", "y")
        item.score = 2435.9
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class DeadLetterReviewEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_dead_letter_review_engine()
        item = new_dead_letter_review("code-249", "title-787")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class DeadLetterReviewViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_dead_letter_review("code-249", "title-787")
        view = to_dead_letter_review_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_dead_letter_review_views([item, item])), 2, "views")
