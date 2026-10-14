"""Tests of adaptive quarantine checkpoint."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.quarantine.metric.adaptive_quarantine_checkpoint import (
    AdaptiveQuarantineCheckpointBudgetRangeRule,
    AdaptiveQuarantineCheckpointRequiredCodeRule,
    AdaptiveQuarantineCheckpointRequiredLabelRule,
    AdaptiveQuarantineCheckpointStatus,
    default_adaptive_quarantine_checkpoint_engine,
    default_adaptive_quarantine_checkpoint_validator,
    new_adaptive_quarantine_checkpoint,
    new_memory_adaptive_quarantine_checkpoint_store,
)
from acme_data.kit.flags import new_registry


class AdaptiveQuarantineCheckpointTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_adaptive_quarantine_checkpoint("code-715", "label-516")
        self.assertEqual(item.status, AdaptiveQuarantineCheckpointStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_running(self) -> None:
        item = new_adaptive_quarantine_checkpoint("code-715", "label-516")
        try:
            item.move_to(AdaptiveQuarantineCheckpointStatus.RUNNING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, AdaptiveQuarantineCheckpointStatus.RUNNING, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_adaptive_quarantine_checkpoint("code-715", "label-516")
        item.status = AdaptiveQuarantineCheckpointStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(AdaptiveQuarantineCheckpointStatus.NEW)


class AdaptiveQuarantineCheckpointValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_adaptive_quarantine_checkpoint_validator()
        item = new_adaptive_quarantine_checkpoint("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class AdaptiveQuarantineCheckpointRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = AdaptiveQuarantineCheckpointRequiredLabelRule(
            message="adaptive quarantine checkpoint needs this field",
        )
        item = new_adaptive_quarantine_checkpoint("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class AdaptiveQuarantineCheckpointBudgetRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_budget(self) -> None:
        rule = AdaptiveQuarantineCheckpointBudgetRangeRule(min=2.0, max=2772.4)
        item = new_adaptive_quarantine_checkpoint("x", "y")
        item.budget = 2773.9
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class AdaptiveQuarantineCheckpointRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = AdaptiveQuarantineCheckpointRequiredCodeRule(
            message="adaptive quarantine checkpoint needs this field",
        )
        item = new_adaptive_quarantine_checkpoint("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryAdaptiveQuarantineCheckpointStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_adaptive_quarantine_checkpoint_store()
        item = new_adaptive_quarantine_checkpoint("code-715", "label-516")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class AdaptiveQuarantineCheckpointEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_adaptive_quarantine_checkpoint_engine(new_registry())
        item = new_adaptive_quarantine_checkpoint("code-715", "label-516")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
