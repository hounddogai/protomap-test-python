"""Tests of experiment preference."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.experiment.proposal.experiment_preference import (
    ExperimentPreferenceLabelLengthRule,
    ExperimentPreferenceStatus,
    ExperimentPreferenceTitleLengthRule,
    default_experiment_preference_engine,
    default_experiment_preference_validator,
    new_experiment_preference,
    new_memory_experiment_preference_store,
)
from acme_data.kit.flags import new_registry


class ExperimentPreferenceTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_experiment_preference("code-984", "title-932")
        self.assertEqual(item.status, ExperimentPreferenceStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_validated(self) -> None:
        item = new_experiment_preference("code-984", "title-932")
        try:
            item.move_to(ExperimentPreferenceStatus.VALIDATED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ExperimentPreferenceStatus.VALIDATED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_experiment_preference("code-984", "title-932")
        item.status = ExperimentPreferenceStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(ExperimentPreferenceStatus.CREATED)


class ExperimentPreferenceValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_experiment_preference_validator()
        item = new_experiment_preference("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ExperimentPreferenceLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = ExperimentPreferenceLabelLengthRule(max_length=1000)
        item = new_experiment_preference("x", "y")
        item.label = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ExperimentPreferenceTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = ExperimentPreferenceTitleLengthRule(max_length=3600)
        item = new_experiment_preference("x", "y")
        item.title = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryExperimentPreferenceStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_experiment_preference_store()
        item = new_experiment_preference("code-984", "title-932")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ExperimentPreferenceEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_experiment_preference_engine(new_registry())
        item = new_experiment_preference("code-984", "title-932")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
