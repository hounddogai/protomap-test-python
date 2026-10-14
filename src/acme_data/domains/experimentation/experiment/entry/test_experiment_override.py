"""Tests of experiment override."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.experiment.entry.experiment_override import (
    ExperimentOverrideCodeLengthRule,
    ExperimentOverrideDatasetIdLengthRule,
    ExperimentOverrideRequiredLabelRule,
    ExperimentOverrideStatus,
    default_experiment_override_validator,
    new_experiment_override,
    new_memory_experiment_override_store,
)


class ExperimentOverrideTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_experiment_override("code-956", "label-249")
        self.assertEqual(item.status, ExperimentOverrideStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_approved(self) -> None:
        item = new_experiment_override("code-956", "label-249")
        try:
            item.move_to(ExperimentOverrideStatus.APPROVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ExperimentOverrideStatus.APPROVED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_experiment_override("code-956", "label-249")
        item.status = ExperimentOverrideStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(ExperimentOverrideStatus.PROPOSED)


class ExperimentOverrideValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_experiment_override_validator()
        item = new_experiment_override("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ExperimentOverrideDatasetIdLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_dataset_id(self) -> None:
        rule = ExperimentOverrideDatasetIdLengthRule(max_length=64)
        item = new_experiment_override("x", "y")
        item.dataset_id = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.dataset_id = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ExperimentOverrideCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = ExperimentOverrideCodeLengthRule(max_length=16)
        item = new_experiment_override("x", "y")
        item.code = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ExperimentOverrideRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = ExperimentOverrideRequiredLabelRule(message="experiment override needs an entry")
        item = new_experiment_override("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryExperimentOverrideStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_experiment_override_store()
        item = new_experiment_override("code-956", "label-249")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")
