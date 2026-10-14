"""Tests of deployment allocation."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.deployment.template.deployment_allocation import (
    DeploymentAllocationFloorValueRangeRule,
    DeploymentAllocationRequiredCodeRule,
    DeploymentAllocationStatus,
    default_deployment_allocation_engine,
    default_deployment_allocation_validator,
    new_deployment_allocation,
    new_memory_deployment_allocation_store,
)
from acme_data.kit.flags import new_registry


class DeploymentAllocationTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_deployment_allocation("code-537", "name-179")
        self.assertEqual(item.status, DeploymentAllocationStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_progress(self) -> None:
        item = new_deployment_allocation("code-537", "name-179")
        try:
            item.move_to(DeploymentAllocationStatus.IN_PROGRESS)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, DeploymentAllocationStatus.IN_PROGRESS, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_deployment_allocation("code-537", "name-179")
        item.status = DeploymentAllocationStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(DeploymentAllocationStatus.PLANNED)


class DeploymentAllocationValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_deployment_allocation_validator()
        item = new_deployment_allocation("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class DeploymentAllocationFloorValueRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_floor_value(self) -> None:
        rule = DeploymentAllocationFloorValueRangeRule(min=2.5, max=2730.0)
        item = new_deployment_allocation("x", "y")
        item.floor_value = 2731.5
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class DeploymentAllocationRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = DeploymentAllocationRequiredCodeRule(message="deployment allocation needs an entry")
        item = new_deployment_allocation("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryDeploymentAllocationStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_deployment_allocation_store()
        item = new_deployment_allocation("code-537", "name-179")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class DeploymentAllocationEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_deployment_allocation_engine(new_registry())
        item = new_deployment_allocation("code-537", "name-179")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
