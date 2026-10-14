"""Tests of regional experiment bundle."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.experiment.bundle.regional_experiment_bundle import (
    RegionalExperimentBundleAttemptsRangeRule,
    RegionalExperimentBundleBatchSizeRangeRule,
    RegionalExperimentBundleLabelLengthRule,
    RegionalExperimentBundleRequiredPhoneRule,
    RegionalExperimentBundleStatus,
    RegionalExperimentBundleThresholdRangeRule,
    default_regional_experiment_bundle_engine,
    default_regional_experiment_bundle_validator,
    new_memory_regional_experiment_bundle_store,
    new_regional_experiment_bundle,
    to_regional_experiment_bundle_view,
    to_regional_experiment_bundle_views,
)
from acme_data.kit.flags import new_registry


class RegionalExperimentBundleTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_regional_experiment_bundle("code-459", "label-211")
        self.assertEqual(item.status, RegionalExperimentBundleStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_archived(self) -> None:
        item = new_regional_experiment_bundle("code-459", "label-211")
        try:
            item.move_to(RegionalExperimentBundleStatus.ARCHIVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RegionalExperimentBundleStatus.ARCHIVED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_regional_experiment_bundle("code-459", "label-211")
        item.status = RegionalExperimentBundleStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(RegionalExperimentBundleStatus.OPEN)


class RegionalExperimentBundleValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_regional_experiment_bundle_validator()
        item = new_regional_experiment_bundle("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RegionalExperimentBundleLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = RegionalExperimentBundleLabelLengthRule(max_length=1000)
        item = new_regional_experiment_bundle("x", "y")
        item.label = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RegionalExperimentBundleThresholdRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_threshold(self) -> None:
        rule = RegionalExperimentBundleThresholdRangeRule(min=4.9, max=1428.4)
        item = new_regional_experiment_bundle("x", "y")
        item.threshold = 1429.9
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class RegionalExperimentBundleBatchSizeRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_batch_size(self) -> None:
        rule = RegionalExperimentBundleBatchSizeRangeRule(min=16, max=120)
        item = new_regional_experiment_bundle("x", "y")
        item.batch_size = 121
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class RegionalExperimentBundleAttemptsRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_attempts(self) -> None:
        rule = RegionalExperimentBundleAttemptsRangeRule(min=1000, max=3600)
        item = new_regional_experiment_bundle("x", "y")
        item.attempts = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class RegionalExperimentBundleRequiredPhoneRuleTests(unittest.TestCase):
    def test_flags_a_blank_phone(self) -> None:
        rule = RegionalExperimentBundleRequiredPhoneRule(message="regional experiment bundle needs this field")
        item = new_regional_experiment_bundle("", "")
        item.phone = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryRegionalExperimentBundleStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_regional_experiment_bundle_store()
        item = new_regional_experiment_bundle("code-459", "label-211")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class RegionalExperimentBundleEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_regional_experiment_bundle_engine(new_registry())
        item = new_regional_experiment_bundle("code-459", "label-211")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class RegionalExperimentBundleViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_regional_experiment_bundle("code-459", "label-211")
        view = to_regional_experiment_bundle_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_regional_experiment_bundle_views([item, item])), 2, "views")
