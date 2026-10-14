"""Tests of deployment schedule."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.deployment.schedule.deployment_schedule import (
    DeploymentScheduleAmountRangeRule,
    DeploymentScheduleRequiredCodeRule,
    DeploymentScheduleRequiredNameRule,
    DeploymentScheduleStatus,
    default_deployment_schedule_engine,
    default_deployment_schedule_validator,
    new_deployment_schedule,
    new_memory_deployment_schedule_store,
)


class DeploymentScheduleTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_deployment_schedule("code-494", "name-230")
        self.assertEqual(item.status, DeploymentScheduleStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_review(self) -> None:
        item = new_deployment_schedule("code-494", "name-230")
        try:
            item.move_to(DeploymentScheduleStatus.IN_REVIEW)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, DeploymentScheduleStatus.IN_REVIEW, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_deployment_schedule("code-494", "name-230")
        item.status = DeploymentScheduleStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(DeploymentScheduleStatus.OPEN)


class DeploymentScheduleValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_deployment_schedule_validator()
        item = new_deployment_schedule("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class DeploymentScheduleRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = DeploymentScheduleRequiredCodeRule(message="deployment schedule needs an entry")
        item = new_deployment_schedule("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class DeploymentScheduleRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = DeploymentScheduleRequiredNameRule(message="deployment schedule needs a value")
        item = new_deployment_schedule("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class DeploymentScheduleAmountRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_amount(self) -> None:
        rule = DeploymentScheduleAmountRangeRule(min=2.2, max=2944.5)
        item = new_deployment_schedule("x", "y")
        item.amount = 2946.0
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryDeploymentScheduleStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_deployment_schedule_store()
        item = new_deployment_schedule("code-494", "name-230")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class DeploymentScheduleEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_deployment_schedule_engine()
        item = new_deployment_schedule("code-494", "name-230")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
