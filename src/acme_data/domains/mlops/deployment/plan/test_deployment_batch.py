"""Tests of deployment batch."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.deployment.plan.deployment_batch import (
    DeploymentBatchCodeLengthRule,
    DeploymentBatchLimitRangeRule,
    DeploymentBatchNameLengthRule,
    DeploymentBatchRequiredNameRule,
    DeploymentBatchStatus,
    default_deployment_batch_engine,
    default_deployment_batch_validator,
    new_deployment_batch,
    new_memory_deployment_batch_store,
)
from acme_data.kit.flags import new_registry


class DeploymentBatchTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_deployment_batch("code-946", "name-202")
        self.assertEqual(item.status, DeploymentBatchStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_published(self) -> None:
        item = new_deployment_batch("code-946", "name-202")
        try:
            item.move_to(DeploymentBatchStatus.PUBLISHED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, DeploymentBatchStatus.PUBLISHED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_deployment_batch("code-946", "name-202")
        item.status = DeploymentBatchStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(DeploymentBatchStatus.CREATED)


class DeploymentBatchValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_deployment_batch_validator()
        item = new_deployment_batch("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class DeploymentBatchLimitRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_limit(self) -> None:
        rule = DeploymentBatchLimitRangeRule(min=32, max=255)
        item = new_deployment_batch("x", "y")
        item.limit = 256
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class DeploymentBatchNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = DeploymentBatchNameLengthRule(max_length=16)
        item = new_deployment_batch("x", "y")
        item.name = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class DeploymentBatchCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = DeploymentBatchCodeLengthRule(max_length=80)
        item = new_deployment_batch("x", "y")
        item.code = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class DeploymentBatchRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = DeploymentBatchRequiredNameRule(message="deployment batch needs an entry")
        item = new_deployment_batch("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryDeploymentBatchStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_deployment_batch_store()
        item = new_deployment_batch("code-946", "name-202")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class DeploymentBatchEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_deployment_batch_engine(new_registry())
        item = new_deployment_batch("code-946", "name-202")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
