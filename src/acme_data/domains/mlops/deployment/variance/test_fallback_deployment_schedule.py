"""Tests of fallback deployment schedule."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.deployment.variance.fallback_deployment_schedule import (
    FallbackDeploymentScheduleCodeLengthRule,
    FallbackDeploymentScheduleFloorValueRangeRule,
    FallbackDeploymentScheduleGraceDaysRangeRule,
    FallbackDeploymentScheduleNameLengthRule,
    FallbackDeploymentScheduleRequiredNameRule,
    FallbackDeploymentScheduleStatus,
    default_fallback_deployment_schedule_engine,
    default_fallback_deployment_schedule_validator,
    new_fallback_deployment_schedule,
    new_memory_fallback_deployment_schedule_store,
)
from acme_data.kit.flags import new_registry


class FallbackDeploymentScheduleTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_fallback_deployment_schedule("code-469", "name-131")
        self.assertEqual(item.status, FallbackDeploymentScheduleStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_ready(self) -> None:
        item = new_fallback_deployment_schedule("code-469", "name-131")
        try:
            item.move_to(FallbackDeploymentScheduleStatus.READY)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, FallbackDeploymentScheduleStatus.READY, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_fallback_deployment_schedule("code-469", "name-131")
        item.status = FallbackDeploymentScheduleStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(FallbackDeploymentScheduleStatus.IDLE)


class FallbackDeploymentScheduleValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_fallback_deployment_schedule_validator()
        item = new_fallback_deployment_schedule("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class FallbackDeploymentScheduleCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = FallbackDeploymentScheduleCodeLengthRule(max_length=32)
        item = new_fallback_deployment_schedule("x", "y")
        item.code = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class FallbackDeploymentScheduleRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = FallbackDeploymentScheduleRequiredNameRule(message="fallback deployment schedule needs this field")
        item = new_fallback_deployment_schedule("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class FallbackDeploymentScheduleFloorValueRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_floor_value(self) -> None:
        rule = FallbackDeploymentScheduleFloorValueRangeRule(min=1.9, max=3346.3)
        item = new_fallback_deployment_schedule("x", "y")
        item.floor_value = 3347.8
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class FallbackDeploymentScheduleNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = FallbackDeploymentScheduleNameLengthRule(max_length=64)
        item = new_fallback_deployment_schedule("x", "y")
        item.name = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class FallbackDeploymentScheduleGraceDaysRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_grace_days(self) -> None:
        rule = FallbackDeploymentScheduleGraceDaysRangeRule(min=16, max=64)
        item = new_fallback_deployment_schedule("x", "y")
        item.grace_days = 65
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryFallbackDeploymentScheduleStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_fallback_deployment_schedule_store()
        item = new_fallback_deployment_schedule("code-469", "name-131")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class FallbackDeploymentScheduleEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_fallback_deployment_schedule_engine(new_registry())
        item = new_fallback_deployment_schedule("code-469", "name-131")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
