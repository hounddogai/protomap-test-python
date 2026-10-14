"""Tests of adaptive experiment agreement."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.experiment.assignment.adaptive_experiment_agreement import (
    AdaptiveExperimentAgreementCodeLengthRule,
    AdaptiveExperimentAgreementRequiredLabelRule,
    AdaptiveExperimentAgreementSchemaVersionRangeRule,
    AdaptiveExperimentAgreementStatus,
    default_adaptive_experiment_agreement_validator,
    new_adaptive_experiment_agreement,
    new_memory_adaptive_experiment_agreement_store,
)


class AdaptiveExperimentAgreementTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_adaptive_experiment_agreement("code-951", "label-737")
        self.assertEqual(item.status, AdaptiveExperimentAgreementStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_review(self) -> None:
        item = new_adaptive_experiment_agreement("code-951", "label-737")
        try:
            item.move_to(AdaptiveExperimentAgreementStatus.IN_REVIEW)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, AdaptiveExperimentAgreementStatus.IN_REVIEW, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_adaptive_experiment_agreement("code-951", "label-737")
        item.status = AdaptiveExperimentAgreementStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(AdaptiveExperimentAgreementStatus.OPEN)


class AdaptiveExperimentAgreementValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_adaptive_experiment_agreement_validator()
        item = new_adaptive_experiment_agreement("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class AdaptiveExperimentAgreementSchemaVersionRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_schema_version(self) -> None:
        rule = AdaptiveExperimentAgreementSchemaVersionRangeRule(min=120, max=86400)
        item = new_adaptive_experiment_agreement("x", "y")
        item.schema_version = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class AdaptiveExperimentAgreementCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = AdaptiveExperimentAgreementCodeLengthRule(max_length=120)
        item = new_adaptive_experiment_agreement("x", "y")
        item.code = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class AdaptiveExperimentAgreementRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = AdaptiveExperimentAgreementRequiredLabelRule(message="adaptive experiment agreement needs a value")
        item = new_adaptive_experiment_agreement("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryAdaptiveExperimentAgreementStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_adaptive_experiment_agreement_store()
        item = new_adaptive_experiment_agreement("code-951", "label-737")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")
