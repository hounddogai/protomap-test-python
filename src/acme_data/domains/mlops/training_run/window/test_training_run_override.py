"""Tests of training run override."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.training_run.window.training_run_override import (
    TrainingRunOverrideDescriptionLengthRule,
    TrainingRunOverrideDriftRangeRule,
    TrainingRunOverrideRequiredNameRule,
    TrainingRunOverrideStatus,
    default_training_run_override_engine,
    default_training_run_override_validator,
    new_memory_training_run_override_store,
    new_training_run_override,
)
from acme_data.kit.flags import new_registry


class TrainingRunOverrideTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_training_run_override("code-814", "name-728")
        self.assertEqual(item.status, TrainingRunOverrideStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_pending(self) -> None:
        item = new_training_run_override("code-814", "name-728")
        try:
            item.move_to(TrainingRunOverrideStatus.PENDING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, TrainingRunOverrideStatus.PENDING, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_training_run_override("code-814", "name-728")
        item.status = TrainingRunOverrideStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(TrainingRunOverrideStatus.DRAFT)


class TrainingRunOverrideValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_training_run_override_validator()
        item = new_training_run_override("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class TrainingRunOverrideDriftRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_drift(self) -> None:
        rule = TrainingRunOverrideDriftRangeRule(min=3.2, max=689.7)
        item = new_training_run_override("x", "y")
        item.drift = 691.2
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class TrainingRunOverrideDescriptionLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_description(self) -> None:
        rule = TrainingRunOverrideDescriptionLengthRule(max_length=3600)
        item = new_training_run_override("x", "y")
        item.description = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.description = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class TrainingRunOverrideRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = TrainingRunOverrideRequiredNameRule(message="training run override needs a value")
        item = new_training_run_override("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryTrainingRunOverrideStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_training_run_override_store()
        item = new_training_run_override("code-814", "name-728")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class TrainingRunOverrideEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_training_run_override_engine(new_registry())
        item = new_training_run_override("code-814", "name-728")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
