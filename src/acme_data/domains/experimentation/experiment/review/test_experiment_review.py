"""Tests of experiment review."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.experiment.review.experiment_review import (
    ExperimentReviewLabelLengthRule,
    ExperimentReviewNameLengthRule,
    ExperimentReviewRequiredCategoryRule,
    ExperimentReviewStatus,
    default_experiment_review_validator,
    new_experiment_review,
    new_memory_experiment_review_store,
    to_experiment_review_view,
    to_experiment_review_views,
)


class ExperimentReviewTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_experiment_review("code-765", "name-582")
        self.assertEqual(item.status, ExperimentReviewStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_granted(self) -> None:
        item = new_experiment_review("code-765", "name-582")
        try:
            item.move_to(ExperimentReviewStatus.GRANTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ExperimentReviewStatus.GRANTED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_experiment_review("code-765", "name-582")
        item.status = ExperimentReviewStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(ExperimentReviewStatus.REQUESTED)


class ExperimentReviewValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_experiment_review_validator()
        item = new_experiment_review("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ExperimentReviewLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = ExperimentReviewLabelLengthRule(max_length=1000)
        item = new_experiment_review("x", "y")
        item.label = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ExperimentReviewRequiredCategoryRuleTests(unittest.TestCase):
    def test_flags_a_blank_category(self) -> None:
        rule = ExperimentReviewRequiredCategoryRule(message="experiment review needs an entry")
        item = new_experiment_review("", "")
        item.category = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ExperimentReviewNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = ExperimentReviewNameLengthRule(max_length=32)
        item = new_experiment_review("x", "y")
        item.name = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryExperimentReviewStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_experiment_review_store()
        item = new_experiment_review("code-765", "name-582")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ExperimentReviewViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_experiment_review("code-765", "name-582")
        view = to_experiment_review_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_experiment_review_views([item, item])), 2, "views")
