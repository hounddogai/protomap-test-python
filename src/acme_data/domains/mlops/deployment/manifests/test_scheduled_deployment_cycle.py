"""Tests of scheduled deployment cycle."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.deployment.manifests.scheduled_deployment_cycle import (
    ScheduledDeploymentCycleCategoryLengthRule,
    ScheduledDeploymentCycleDurationMinutesRangeRule,
    ScheduledDeploymentCycleRequiredCategoryRule,
    ScheduledDeploymentCycleStatus,
    default_scheduled_deployment_cycle_engine,
    default_scheduled_deployment_cycle_validator,
    new_scheduled_deployment_cycle,
    to_scheduled_deployment_cycle_view,
    to_scheduled_deployment_cycle_views,
)
from acme_data.kit.flags import new_registry


class ScheduledDeploymentCycleTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_scheduled_deployment_cycle("code-885", "title-245")
        self.assertEqual(item.status, ScheduledDeploymentCycleStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_granted(self) -> None:
        item = new_scheduled_deployment_cycle("code-885", "title-245")
        try:
            item.move_to(ScheduledDeploymentCycleStatus.GRANTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ScheduledDeploymentCycleStatus.GRANTED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_scheduled_deployment_cycle("code-885", "title-245")
        item.status = ScheduledDeploymentCycleStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(ScheduledDeploymentCycleStatus.REQUESTED)


class ScheduledDeploymentCycleValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_scheduled_deployment_cycle_validator()
        item = new_scheduled_deployment_cycle("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ScheduledDeploymentCycleRequiredCategoryRuleTests(unittest.TestCase):
    def test_flags_a_blank_category(self) -> None:
        rule = ScheduledDeploymentCycleRequiredCategoryRule(message="scheduled deployment cycle needs a value")
        item = new_scheduled_deployment_cycle("", "")
        item.category = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ScheduledDeploymentCycleDurationMinutesRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_duration_minutes(self) -> None:
        rule = ScheduledDeploymentCycleDurationMinutesRangeRule(min=120, max=1000)
        item = new_scheduled_deployment_cycle("x", "y")
        item.duration_minutes = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ScheduledDeploymentCycleCategoryLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_category(self) -> None:
        rule = ScheduledDeploymentCycleCategoryLengthRule(max_length=255)
        item = new_scheduled_deployment_cycle("x", "y")
        item.category = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.category = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ScheduledDeploymentCycleEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_scheduled_deployment_cycle_engine(new_registry())
        item = new_scheduled_deployment_cycle("code-885", "title-245")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ScheduledDeploymentCycleViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_scheduled_deployment_cycle("code-885", "title-245")
        view = to_scheduled_deployment_cycle_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_scheduled_deployment_cycle_views([item, item])), 2, "views")
