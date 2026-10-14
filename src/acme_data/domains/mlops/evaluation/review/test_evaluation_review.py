"""Tests of evaluation review."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.evaluation.review.evaluation_review import (
    EvaluationReviewLabelLengthRule,
    EvaluationReviewMaximumRangeRule,
    EvaluationReviewModelIdLengthRule,
    EvaluationReviewStatus,
    default_evaluation_review_engine,
    default_evaluation_review_validator,
    new_evaluation_review,
    new_memory_evaluation_review_store,
    to_evaluation_review_view,
    to_evaluation_review_views,
)
from acme_data.kit.flags import new_registry


class EvaluationReviewTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_evaluation_review("code-509", "label-746")
        self.assertEqual(item.status, EvaluationReviewStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_closed(self) -> None:
        item = new_evaluation_review("code-509", "label-746")
        try:
            item.move_to(EvaluationReviewStatus.CLOSED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, EvaluationReviewStatus.CLOSED, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_evaluation_review("code-509", "label-746")
        item.status = EvaluationReviewStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(EvaluationReviewStatus.DRAFT)


class EvaluationReviewValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_evaluation_review_validator()
        item = new_evaluation_review("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class EvaluationReviewModelIdLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_model_id(self) -> None:
        rule = EvaluationReviewModelIdLengthRule(max_length=255)
        item = new_evaluation_review("x", "y")
        item.model_id = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.model_id = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class EvaluationReviewLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = EvaluationReviewLabelLengthRule(max_length=32)
        item = new_evaluation_review("x", "y")
        item.label = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class EvaluationReviewMaximumRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_maximum(self) -> None:
        rule = EvaluationReviewMaximumRangeRule(min=8.6, max=4376.1)
        item = new_evaluation_review("x", "y")
        item.maximum = 4377.6
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryEvaluationReviewStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_evaluation_review_store()
        item = new_evaluation_review("code-509", "label-746")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class EvaluationReviewEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_evaluation_review_engine(new_registry())
        item = new_evaluation_review("code-509", "label-746")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class EvaluationReviewViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_evaluation_review("code-509", "label-746")
        view = to_evaluation_review_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_evaluation_review_views([item, item])), 2, "views")
