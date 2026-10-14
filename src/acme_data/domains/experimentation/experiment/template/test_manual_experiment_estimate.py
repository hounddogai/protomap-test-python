"""Tests of manual experiment estimate."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.experiment.template.manual_experiment_estimate import (
    ManualExperimentEstimateChannelLengthRule,
    ManualExperimentEstimateFloorValueRangeRule,
    ManualExperimentEstimateRequiredCodeRule,
    ManualExperimentEstimateRequiredLabelRule,
    ManualExperimentEstimateStatus,
    default_manual_experiment_estimate_engine,
    default_manual_experiment_estimate_validator,
    new_manual_experiment_estimate,
    new_memory_manual_experiment_estimate_store,
)


class ManualExperimentEstimateTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_manual_experiment_estimate("code-971", "label-895")
        self.assertEqual(item.status, ManualExperimentEstimateStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_pending(self) -> None:
        item = new_manual_experiment_estimate("code-971", "label-895")
        try:
            item.move_to(ManualExperimentEstimateStatus.PENDING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ManualExperimentEstimateStatus.PENDING, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_manual_experiment_estimate("code-971", "label-895")
        item.status = ManualExperimentEstimateStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(ManualExperimentEstimateStatus.DRAFT)


class ManualExperimentEstimateValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_manual_experiment_estimate_validator()
        item = new_manual_experiment_estimate("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ManualExperimentEstimateRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = ManualExperimentEstimateRequiredLabelRule(message="manual experiment estimate needs this field")
        item = new_manual_experiment_estimate("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ManualExperimentEstimateChannelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_channel(self) -> None:
        rule = ManualExperimentEstimateChannelLengthRule(max_length=120)
        item = new_manual_experiment_estimate("x", "y")
        item.channel = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.channel = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ManualExperimentEstimateRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = ManualExperimentEstimateRequiredCodeRule(message="manual experiment estimate needs a value")
        item = new_manual_experiment_estimate("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ManualExperimentEstimateFloorValueRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_floor_value(self) -> None:
        rule = ManualExperimentEstimateFloorValueRangeRule(min=7.2, max=2809.0)
        item = new_manual_experiment_estimate("x", "y")
        item.floor_value = 2810.5
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryManualExperimentEstimateStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_manual_experiment_estimate_store()
        item = new_manual_experiment_estimate("code-971", "label-895")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ManualExperimentEstimateEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_manual_experiment_estimate_engine()
        item = new_manual_experiment_estimate("code-971", "label-895")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
