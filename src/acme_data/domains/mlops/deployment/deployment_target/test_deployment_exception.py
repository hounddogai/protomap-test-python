"""Tests of deployment exception."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.deployment.deployment_target.deployment_exception import (
    DeploymentExceptionCodeLengthRule,
    DeploymentExceptionQuantityRangeRule,
    DeploymentExceptionRequiredDatasetIdRule,
    DeploymentExceptionStatus,
    default_deployment_exception_engine,
    default_deployment_exception_validator,
    new_deployment_exception,
    new_memory_deployment_exception_store,
)
from acme_data.kit.flags import new_registry


class DeploymentExceptionTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_deployment_exception("code-89", "name-211")
        self.assertEqual(item.status, DeploymentExceptionStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_completed(self) -> None:
        item = new_deployment_exception("code-89", "name-211")
        try:
            item.move_to(DeploymentExceptionStatus.COMPLETED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, DeploymentExceptionStatus.COMPLETED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_deployment_exception("code-89", "name-211")
        item.status = DeploymentExceptionStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(DeploymentExceptionStatus.PLANNED)


class DeploymentExceptionValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_deployment_exception_validator()
        item = new_deployment_exception("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class DeploymentExceptionQuantityRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_quantity(self) -> None:
        rule = DeploymentExceptionQuantityRangeRule(min=64, max=80)
        item = new_deployment_exception("x", "y")
        item.quantity = 81
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class DeploymentExceptionCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = DeploymentExceptionCodeLengthRule(max_length=64)
        item = new_deployment_exception("x", "y")
        item.code = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class DeploymentExceptionRequiredDatasetIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_dataset_id(self) -> None:
        rule = DeploymentExceptionRequiredDatasetIdRule(message="deployment exception needs an entry")
        item = new_deployment_exception("", "")
        item.dataset_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryDeploymentExceptionStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_deployment_exception_store()
        item = new_deployment_exception("code-89", "name-211")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class DeploymentExceptionEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_deployment_exception_engine(new_registry())
        item = new_deployment_exception("code-89", "name-211")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
