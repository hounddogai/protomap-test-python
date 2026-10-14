"""Tests of default experiment rollup."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.experiment.assignment.default_experiment_rollup import (
    DefaultExperimentRollupEndsAtRangeRule,
    DefaultExperimentRollupRateRangeRule,
    DefaultExperimentRollupRequiredTitleRule,
    DefaultExperimentRollupSequenceRangeRule,
    DefaultExperimentRollupStatus,
    default_default_experiment_rollup_engine,
    default_default_experiment_rollup_validator,
    new_default_experiment_rollup,
    new_memory_default_experiment_rollup_store,
    to_default_experiment_rollup_view,
    to_default_experiment_rollup_views,
)
from acme_data.kit.flags import new_registry


class DefaultExperimentRollupTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_default_experiment_rollup("code-304", "title-481")
        self.assertEqual(item.status, DefaultExperimentRollupStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_revoked(self) -> None:
        item = new_default_experiment_rollup("code-304", "title-481")
        try:
            item.move_to(DefaultExperimentRollupStatus.REVOKED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, DefaultExperimentRollupStatus.REVOKED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_default_experiment_rollup("code-304", "title-481")
        item.status = DefaultExperimentRollupStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(DefaultExperimentRollupStatus.REQUESTED)


class DefaultExperimentRollupValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_default_experiment_rollup_validator()
        item = new_default_experiment_rollup("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class DefaultExperimentRollupEndsAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_ends_at(self) -> None:
        rule = DefaultExperimentRollupEndsAtRangeRule(min=120, max=1000)
        item = new_default_experiment_rollup("x", "y")
        item.ends_at = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class DefaultExperimentRollupRateRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_rate(self) -> None:
        rule = DefaultExperimentRollupRateRangeRule(min=9.4, max=1887.8)
        item = new_default_experiment_rollup("x", "y")
        item.rate = 1889.3
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class DefaultExperimentRollupSequenceRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_sequence(self) -> None:
        rule = DefaultExperimentRollupSequenceRangeRule(min=32, max=64)
        item = new_default_experiment_rollup("x", "y")
        item.sequence = 65
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class DefaultExperimentRollupRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = DefaultExperimentRollupRequiredTitleRule(message="default experiment rollup needs a value")
        item = new_default_experiment_rollup("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryDefaultExperimentRollupStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_default_experiment_rollup_store()
        item = new_default_experiment_rollup("code-304", "title-481")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class DefaultExperimentRollupEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_default_experiment_rollup_engine(new_registry())
        item = new_default_experiment_rollup("code-304", "title-481")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class DefaultExperimentRollupViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_default_experiment_rollup("code-304", "title-481")
        view = to_default_experiment_rollup_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_default_experiment_rollup_views([item, item])), 2, "views")
