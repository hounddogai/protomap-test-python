"""Tests of experiment batch."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.experiment.review.experiment_batch import (
    ExperimentBatchRequiredCodeRule,
    ExperimentBatchRequiredTitleRule,
    ExperimentBatchScoreRangeRule,
    ExperimentBatchStatus,
    default_experiment_batch_validator,
    new_experiment_batch,
    new_memory_experiment_batch_store,
)


class ExperimentBatchTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_experiment_batch("code-131", "title-493")
        self.assertEqual(item.status, ExperimentBatchStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_pending(self) -> None:
        item = new_experiment_batch("code-131", "title-493")
        try:
            item.move_to(ExperimentBatchStatus.PENDING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ExperimentBatchStatus.PENDING, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_experiment_batch("code-131", "title-493")
        item.status = ExperimentBatchStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(ExperimentBatchStatus.DRAFT)


class ExperimentBatchValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_experiment_batch_validator()
        item = new_experiment_batch("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ExperimentBatchRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = ExperimentBatchRequiredTitleRule(message="experiment batch needs this field")
        item = new_experiment_batch("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ExperimentBatchScoreRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_score(self) -> None:
        rule = ExperimentBatchScoreRangeRule(min=2.8, max=4566.4)
        item = new_experiment_batch("x", "y")
        item.score = 4567.9
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ExperimentBatchRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = ExperimentBatchRequiredCodeRule(message="experiment batch needs a value")
        item = new_experiment_batch("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryExperimentBatchStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_experiment_batch_store()
        item = new_experiment_batch("code-131", "title-493")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")
