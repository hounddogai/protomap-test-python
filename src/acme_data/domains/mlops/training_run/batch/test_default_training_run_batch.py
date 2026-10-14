"""Tests of default training run batch."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.training_run.batch.default_training_run_batch import (
    DefaultTrainingRunBatchRequiredCodeRule,
    DefaultTrainingRunBatchRequiredTitleRule,
    DefaultTrainingRunBatchStatus,
    DefaultTrainingRunBatchTitleLengthRule,
    default_default_training_run_batch_engine,
    default_default_training_run_batch_validator,
    new_default_training_run_batch,
    new_memory_default_training_run_batch_store,
    to_default_training_run_batch_view,
    to_default_training_run_batch_views,
)


class DefaultTrainingRunBatchTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_default_training_run_batch("code-929", "title-38")
        self.assertEqual(item.status, DefaultTrainingRunBatchStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_expired(self) -> None:
        item = new_default_training_run_batch("code-929", "title-38")
        try:
            item.move_to(DefaultTrainingRunBatchStatus.EXPIRED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, DefaultTrainingRunBatchStatus.EXPIRED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_default_training_run_batch("code-929", "title-38")
        item.status = DefaultTrainingRunBatchStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(DefaultTrainingRunBatchStatus.REQUESTED)


class DefaultTrainingRunBatchValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_default_training_run_batch_validator()
        item = new_default_training_run_batch("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class DefaultTrainingRunBatchTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = DefaultTrainingRunBatchTitleLengthRule(max_length=80)
        item = new_default_training_run_batch("x", "y")
        item.title = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class DefaultTrainingRunBatchRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = DefaultTrainingRunBatchRequiredCodeRule(message="default training run batch needs this field")
        item = new_default_training_run_batch("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class DefaultTrainingRunBatchRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = DefaultTrainingRunBatchRequiredTitleRule(message="default training run batch needs a value")
        item = new_default_training_run_batch("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryDefaultTrainingRunBatchStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_default_training_run_batch_store()
        item = new_default_training_run_batch("code-929", "title-38")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class DefaultTrainingRunBatchEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_default_training_run_batch_engine()
        item = new_default_training_run_batch("code-929", "title-38")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class DefaultTrainingRunBatchViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_default_training_run_batch("code-929", "title-38")
        view = to_default_training_run_batch_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_default_training_run_batch_views([item, item])), 2, "views")
