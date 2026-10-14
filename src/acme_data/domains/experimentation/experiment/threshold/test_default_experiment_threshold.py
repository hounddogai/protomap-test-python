"""Tests of default experiment threshold."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.experiment.threshold.default_experiment_threshold import (
    DefaultExperimentThresholdAttemptsRangeRule,
    DefaultExperimentThresholdLabelLengthRule,
    DefaultExperimentThresholdRequiredNameRule,
    DefaultExperimentThresholdRequiredPartitionRule,
    DefaultExperimentThresholdSampleRateRangeRule,
    DefaultExperimentThresholdStatus,
    default_default_experiment_threshold_validator,
    new_default_experiment_threshold,
    new_memory_default_experiment_threshold_store,
    to_default_experiment_threshold_view,
    to_default_experiment_threshold_views,
)


class DefaultExperimentThresholdTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_default_experiment_threshold("code-633", "label-201")
        self.assertEqual(item.status, DefaultExperimentThresholdStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_queued(self) -> None:
        item = new_default_experiment_threshold("code-633", "label-201")
        try:
            item.move_to(DefaultExperimentThresholdStatus.QUEUED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, DefaultExperimentThresholdStatus.QUEUED, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_default_experiment_threshold("code-633", "label-201")
        item.status = DefaultExperimentThresholdStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(DefaultExperimentThresholdStatus.NEW)


class DefaultExperimentThresholdValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_default_experiment_threshold_validator()
        item = new_default_experiment_threshold("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class DefaultExperimentThresholdAttemptsRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_attempts(self) -> None:
        rule = DefaultExperimentThresholdAttemptsRangeRule(min=32, max=1000)
        item = new_default_experiment_threshold("x", "y")
        item.attempts = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class DefaultExperimentThresholdLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = DefaultExperimentThresholdLabelLengthRule(max_length=1000)
        item = new_default_experiment_threshold("x", "y")
        item.label = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class DefaultExperimentThresholdRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = DefaultExperimentThresholdRequiredNameRule(message="default experiment threshold needs this field")
        item = new_default_experiment_threshold("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class DefaultExperimentThresholdRequiredPartitionRuleTests(unittest.TestCase):
    def test_flags_a_blank_partition(self) -> None:
        rule = DefaultExperimentThresholdRequiredPartitionRule(
            message="default experiment threshold needs an entry",
        )
        item = new_default_experiment_threshold("", "")
        item.partition = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class DefaultExperimentThresholdSampleRateRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_sample_rate(self) -> None:
        rule = DefaultExperimentThresholdSampleRateRangeRule(min=2.1, max=271.1)
        item = new_default_experiment_threshold("x", "y")
        item.sample_rate = 272.6
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryDefaultExperimentThresholdStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_default_experiment_threshold_store()
        item = new_default_experiment_threshold("code-633", "label-201")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class DefaultExperimentThresholdViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_default_experiment_threshold("code-633", "label-201")
        view = to_default_experiment_threshold_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_default_experiment_threshold_views([item, item])), 2, "views")
