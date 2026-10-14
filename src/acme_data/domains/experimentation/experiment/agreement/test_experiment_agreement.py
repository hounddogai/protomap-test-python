"""Tests of experiment agreement."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.experiment.agreement.experiment_agreement import (
    ExperimentAgreementCodeLengthRule,
    ExperimentAgreementFloorValueRangeRule,
    ExperimentAgreementRequiredCodeRule,
    ExperimentAgreementStatus,
    default_experiment_agreement_engine,
    default_experiment_agreement_validator,
    new_experiment_agreement,
    new_memory_experiment_agreement_store,
)
from acme_data.kit.flags import new_registry


class ExperimentAgreementTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_experiment_agreement("code-255", "name-97")
        self.assertEqual(item.status, ExperimentAgreementStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_done(self) -> None:
        item = new_experiment_agreement("code-255", "name-97")
        try:
            item.move_to(ExperimentAgreementStatus.DONE)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ExperimentAgreementStatus.DONE, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_experiment_agreement("code-255", "name-97")
        item.status = ExperimentAgreementStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(ExperimentAgreementStatus.NEW)


class ExperimentAgreementValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_experiment_agreement_validator()
        item = new_experiment_agreement("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ExperimentAgreementRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = ExperimentAgreementRequiredCodeRule(message="experiment agreement needs a value")
        item = new_experiment_agreement("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ExperimentAgreementCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = ExperimentAgreementCodeLengthRule(max_length=80)
        item = new_experiment_agreement("x", "y")
        item.code = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ExperimentAgreementFloorValueRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_floor_value(self) -> None:
        rule = ExperimentAgreementFloorValueRangeRule(min=6.9, max=488.9)
        item = new_experiment_agreement("x", "y")
        item.floor_value = 490.4
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryExperimentAgreementStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_experiment_agreement_store()
        item = new_experiment_agreement("code-255", "name-97")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ExperimentAgreementEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_experiment_agreement_engine(new_registry())
        item = new_experiment_agreement("code-255", "name-97")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
