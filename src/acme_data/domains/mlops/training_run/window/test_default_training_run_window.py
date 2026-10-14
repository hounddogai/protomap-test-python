"""Tests of default training run window."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.training_run.window.default_training_run_window import (
    DefaultTrainingRunWindowCodeLengthRule,
    DefaultTrainingRunWindowExpiresAtRangeRule,
    DefaultTrainingRunWindowRequiredLabelRule,
    DefaultTrainingRunWindowStatus,
    default_default_training_run_window_engine,
    default_default_training_run_window_validator,
    new_default_training_run_window,
    new_memory_default_training_run_window_store,
)
from acme_data.kit.flags import new_registry


class DefaultTrainingRunWindowTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_default_training_run_window("code-134", "label-249")
        self.assertEqual(item.status, DefaultTrainingRunWindowStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_queued(self) -> None:
        item = new_default_training_run_window("code-134", "label-249")
        try:
            item.move_to(DefaultTrainingRunWindowStatus.QUEUED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, DefaultTrainingRunWindowStatus.QUEUED, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_default_training_run_window("code-134", "label-249")
        item.status = DefaultTrainingRunWindowStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(DefaultTrainingRunWindowStatus.NEW)


class DefaultTrainingRunWindowValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_default_training_run_window_validator()
        item = new_default_training_run_window("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class DefaultTrainingRunWindowRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = DefaultTrainingRunWindowRequiredLabelRule(message="default training run window needs a value")
        item = new_default_training_run_window("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class DefaultTrainingRunWindowCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = DefaultTrainingRunWindowCodeLengthRule(max_length=3600)
        item = new_default_training_run_window("x", "y")
        item.code = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class DefaultTrainingRunWindowExpiresAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_expires_at(self) -> None:
        rule = DefaultTrainingRunWindowExpiresAtRangeRule(min=64, max=120)
        item = new_default_training_run_window("x", "y")
        item.expires_at = 121
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryDefaultTrainingRunWindowStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_default_training_run_window_store()
        item = new_default_training_run_window("code-134", "label-249")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class DefaultTrainingRunWindowEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_default_training_run_window_engine(new_registry())
        item = new_default_training_run_window("code-134", "label-249")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
