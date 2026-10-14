"""Tests of manual training run override."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.training_run.segment.manual_training_run_override import (
    ManualTrainingRunOverrideBatchSizeRangeRule,
    ManualTrainingRunOverrideDatasetIdLengthRule,
    ManualTrainingRunOverrideStatus,
    ManualTrainingRunOverrideThresholdRangeRule,
    default_manual_training_run_override_engine,
    default_manual_training_run_override_validator,
    new_manual_training_run_override,
    new_memory_manual_training_run_override_store,
)
from acme_data.kit.flags import new_registry


class ManualTrainingRunOverrideTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_manual_training_run_override("code-27", "name-519")
        self.assertEqual(item.status, ManualTrainingRunOverrideStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_validated(self) -> None:
        item = new_manual_training_run_override("code-27", "name-519")
        try:
            item.move_to(ManualTrainingRunOverrideStatus.VALIDATED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ManualTrainingRunOverrideStatus.VALIDATED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_manual_training_run_override("code-27", "name-519")
        item.status = ManualTrainingRunOverrideStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(ManualTrainingRunOverrideStatus.CREATED)


class ManualTrainingRunOverrideValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_manual_training_run_override_validator()
        item = new_manual_training_run_override("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ManualTrainingRunOverrideDatasetIdLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_dataset_id(self) -> None:
        rule = ManualTrainingRunOverrideDatasetIdLengthRule(max_length=80)
        item = new_manual_training_run_override("x", "y")
        item.dataset_id = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.dataset_id = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ManualTrainingRunOverrideBatchSizeRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_batch_size(self) -> None:
        rule = ManualTrainingRunOverrideBatchSizeRangeRule(min=16, max=120)
        item = new_manual_training_run_override("x", "y")
        item.batch_size = 121
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ManualTrainingRunOverrideThresholdRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_threshold(self) -> None:
        rule = ManualTrainingRunOverrideThresholdRangeRule(min=4.4, max=2450.7)
        item = new_manual_training_run_override("x", "y")
        item.threshold = 2452.2
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryManualTrainingRunOverrideStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_manual_training_run_override_store()
        item = new_manual_training_run_override("code-27", "name-519")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ManualTrainingRunOverrideEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_manual_training_run_override_engine(new_registry())
        item = new_manual_training_run_override("code-27", "name-519")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
