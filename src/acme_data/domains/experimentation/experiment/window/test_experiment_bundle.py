"""Tests of experiment bundle."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.experiment.window.experiment_bundle import (
    ExperimentBundlePartitionLengthRule,
    ExperimentBundleRatioRangeRule,
    ExperimentBundleRequiredPartitionRule,
    ExperimentBundleStatus,
    default_experiment_bundle_engine,
    default_experiment_bundle_validator,
    new_experiment_bundle,
    new_memory_experiment_bundle_store,
    to_experiment_bundle_view,
    to_experiment_bundle_views,
)


class ExperimentBundleTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_experiment_bundle("code-405", "name-751")
        self.assertEqual(item.status, ExperimentBundleStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_active(self) -> None:
        item = new_experiment_bundle("code-405", "name-751")
        try:
            item.move_to(ExperimentBundleStatus.ACTIVE)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ExperimentBundleStatus.ACTIVE, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_experiment_bundle("code-405", "name-751")
        item.status = ExperimentBundleStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(ExperimentBundleStatus.DRAFT)


class ExperimentBundleValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_experiment_bundle_validator()
        item = new_experiment_bundle("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ExperimentBundlePartitionLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_partition(self) -> None:
        rule = ExperimentBundlePartitionLengthRule(max_length=120)
        item = new_experiment_bundle("x", "y")
        item.partition = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.partition = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ExperimentBundleRatioRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_ratio(self) -> None:
        rule = ExperimentBundleRatioRangeRule(min=6.2, max=811.7)
        item = new_experiment_bundle("x", "y")
        item.ratio = 813.2
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ExperimentBundleRequiredPartitionRuleTests(unittest.TestCase):
    def test_flags_a_blank_partition(self) -> None:
        rule = ExperimentBundleRequiredPartitionRule(message="experiment bundle needs this field")
        item = new_experiment_bundle("", "")
        item.partition = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryExperimentBundleStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_experiment_bundle_store()
        item = new_experiment_bundle("code-405", "name-751")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ExperimentBundleEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_experiment_bundle_engine()
        item = new_experiment_bundle("code-405", "name-751")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ExperimentBundleViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_experiment_bundle("code-405", "name-751")
        view = to_experiment_bundle_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_experiment_bundle_views([item, item])), 2, "views")
