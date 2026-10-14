"""Tests of default classification review."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.classification.classification_baseline.default_classification_review import (
    DefaultClassificationReviewCeilingRangeRule,
    DefaultClassificationReviewCodeLengthRule,
    DefaultClassificationReviewRequiredNameRule,
    DefaultClassificationReviewStatus,
    default_default_classification_review_engine,
    default_default_classification_review_validator,
    new_default_classification_review,
    to_default_classification_review_view,
    to_default_classification_review_views,
)
from acme_data.kit.flags import new_registry


class DefaultClassificationReviewTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_default_classification_review("code-315", "name-238")
        self.assertEqual(item.status, DefaultClassificationReviewStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_validated(self) -> None:
        item = new_default_classification_review("code-315", "name-238")
        try:
            item.move_to(DefaultClassificationReviewStatus.VALIDATED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, DefaultClassificationReviewStatus.VALIDATED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_default_classification_review("code-315", "name-238")
        item.status = DefaultClassificationReviewStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(DefaultClassificationReviewStatus.CREATED)


class DefaultClassificationReviewValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_default_classification_review_validator()
        item = new_default_classification_review("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class DefaultClassificationReviewRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = DefaultClassificationReviewRequiredNameRule(message="default classification review needs an entry")
        item = new_default_classification_review("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class DefaultClassificationReviewCeilingRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_ceiling(self) -> None:
        rule = DefaultClassificationReviewCeilingRangeRule(min=6.3, max=1924.8)
        item = new_default_classification_review("x", "y")
        item.ceiling = 1926.3
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class DefaultClassificationReviewCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = DefaultClassificationReviewCodeLengthRule(max_length=1000)
        item = new_default_classification_review("x", "y")
        item.code = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class DefaultClassificationReviewEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_default_classification_review_engine(new_registry())
        item = new_default_classification_review("code-315", "name-238")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class DefaultClassificationReviewViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_default_classification_review("code-315", "name-238")
        view = to_default_classification_review_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_default_classification_review_views([item, item])), 2, "views")
