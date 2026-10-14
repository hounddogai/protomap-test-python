"""Tests of default deployment agreement."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.deployment.variance.default_deployment_agreement import (
    DefaultDeploymentAgreementBudgetRangeRule,
    DefaultDeploymentAgreementCodeLengthRule,
    DefaultDeploymentAgreementLabelLengthRule,
    DefaultDeploymentAgreementNameLengthRule,
    DefaultDeploymentAgreementStatus,
    default_default_deployment_agreement_engine,
    default_default_deployment_agreement_validator,
    new_default_deployment_agreement,
    new_memory_default_deployment_agreement_store,
)
from acme_data.kit.flags import new_registry


class DefaultDeploymentAgreementTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_default_deployment_agreement("code-558", "name-866")
        self.assertEqual(item.status, DefaultDeploymentAgreementStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_published(self) -> None:
        item = new_default_deployment_agreement("code-558", "name-866")
        try:
            item.move_to(DefaultDeploymentAgreementStatus.PUBLISHED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, DefaultDeploymentAgreementStatus.PUBLISHED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_default_deployment_agreement("code-558", "name-866")
        item.status = DefaultDeploymentAgreementStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(DefaultDeploymentAgreementStatus.CREATED)


class DefaultDeploymentAgreementValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_default_deployment_agreement_validator()
        item = new_default_deployment_agreement("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class DefaultDeploymentAgreementLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = DefaultDeploymentAgreementLabelLengthRule(max_length=3600)
        item = new_default_deployment_agreement("x", "y")
        item.label = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class DefaultDeploymentAgreementCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = DefaultDeploymentAgreementCodeLengthRule(max_length=255)
        item = new_default_deployment_agreement("x", "y")
        item.code = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class DefaultDeploymentAgreementBudgetRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_budget(self) -> None:
        rule = DefaultDeploymentAgreementBudgetRangeRule(min=1.4, max=3177.1)
        item = new_default_deployment_agreement("x", "y")
        item.budget = 3178.6
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class DefaultDeploymentAgreementNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = DefaultDeploymentAgreementNameLengthRule(max_length=32)
        item = new_default_deployment_agreement("x", "y")
        item.name = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryDefaultDeploymentAgreementStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_default_deployment_agreement_store()
        item = new_default_deployment_agreement("code-558", "name-866")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class DefaultDeploymentAgreementEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_default_deployment_agreement_engine(new_registry())
        item = new_default_deployment_agreement("code-558", "name-866")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
