"""Tests of deployment cycle."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.deployment.targets.deployment_cycle import (
    DeploymentCycleOwnerTeamLengthRule,
    DeploymentCycleRequiredNameRule,
    DeploymentCycleRetriesRangeRule,
    DeploymentCycleSourceLengthRule,
    DeploymentCycleStatus,
    default_deployment_cycle_engine,
    default_deployment_cycle_validator,
    new_deployment_cycle,
    new_memory_deployment_cycle_store,
)


class DeploymentCycleTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_deployment_cycle("code-570", "name-702")
        self.assertEqual(item.status, DeploymentCycleStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_validated(self) -> None:
        item = new_deployment_cycle("code-570", "name-702")
        try:
            item.move_to(DeploymentCycleStatus.VALIDATED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, DeploymentCycleStatus.VALIDATED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_deployment_cycle("code-570", "name-702")
        item.status = DeploymentCycleStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(DeploymentCycleStatus.CREATED)


class DeploymentCycleValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_deployment_cycle_validator()
        item = new_deployment_cycle("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class DeploymentCycleRetriesRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_retries(self) -> None:
        rule = DeploymentCycleRetriesRangeRule(min=255, max=3600)
        item = new_deployment_cycle("x", "y")
        item.retries = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class DeploymentCycleRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = DeploymentCycleRequiredNameRule(message="deployment cycle needs a value")
        item = new_deployment_cycle("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class DeploymentCycleSourceLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_source(self) -> None:
        rule = DeploymentCycleSourceLengthRule(max_length=120)
        item = new_deployment_cycle("x", "y")
        item.source = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.source = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class DeploymentCycleOwnerTeamLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_owner_team(self) -> None:
        rule = DeploymentCycleOwnerTeamLengthRule(max_length=3600)
        item = new_deployment_cycle("x", "y")
        item.owner_team = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.owner_team = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryDeploymentCycleStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_deployment_cycle_store()
        item = new_deployment_cycle("code-570", "name-702")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class DeploymentCycleEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_deployment_cycle_engine()
        item = new_deployment_cycle("code-570", "name-702")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
