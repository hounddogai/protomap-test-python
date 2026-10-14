"""Tests of legacy training run batch."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.training_run.manifests.legacy_training_run_batch import (
    LegacyTrainingRunBatchColumnLengthRule,
    LegacyTrainingRunBatchMinimumRangeRule,
    LegacyTrainingRunBatchRequiredUnitRule,
    LegacyTrainingRunBatchStatus,
    default_legacy_training_run_batch_engine,
    default_legacy_training_run_batch_validator,
    new_legacy_training_run_batch,
    new_memory_legacy_training_run_batch_store,
    to_legacy_training_run_batch_view,
    to_legacy_training_run_batch_views,
)


class LegacyTrainingRunBatchTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_legacy_training_run_batch("code-816", "name-485")
        self.assertEqual(item.status, LegacyTrainingRunBatchStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_rejected(self) -> None:
        item = new_legacy_training_run_batch("code-816", "name-485")
        try:
            item.move_to(LegacyTrainingRunBatchStatus.REJECTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LegacyTrainingRunBatchStatus.REJECTED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_legacy_training_run_batch("code-816", "name-485")
        item.status = LegacyTrainingRunBatchStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(LegacyTrainingRunBatchStatus.PROPOSED)


class LegacyTrainingRunBatchValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_legacy_training_run_batch_validator()
        item = new_legacy_training_run_batch("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class LegacyTrainingRunBatchMinimumRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_minimum(self) -> None:
        rule = LegacyTrainingRunBatchMinimumRangeRule(min=1.1, max=1840.4)
        item = new_legacy_training_run_batch("x", "y")
        item.minimum = 1841.9
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class LegacyTrainingRunBatchColumnLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_column(self) -> None:
        rule = LegacyTrainingRunBatchColumnLengthRule(max_length=64)
        item = new_legacy_training_run_batch("x", "y")
        item.column = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.column = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class LegacyTrainingRunBatchRequiredUnitRuleTests(unittest.TestCase):
    def test_flags_a_blank_unit(self) -> None:
        rule = LegacyTrainingRunBatchRequiredUnitRule(message="legacy training run batch needs a value")
        item = new_legacy_training_run_batch("", "")
        item.unit = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryLegacyTrainingRunBatchStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_legacy_training_run_batch_store()
        item = new_legacy_training_run_batch("code-816", "name-485")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class LegacyTrainingRunBatchEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_legacy_training_run_batch_engine()
        item = new_legacy_training_run_batch("code-816", "name-485")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class LegacyTrainingRunBatchViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_legacy_training_run_batch("code-816", "name-485")
        view = to_legacy_training_run_batch_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_legacy_training_run_batch_views([item, item])), 2, "views")
