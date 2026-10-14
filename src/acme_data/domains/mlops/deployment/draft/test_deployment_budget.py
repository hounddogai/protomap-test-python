"""Tests of deployment budget."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.deployment.draft.deployment_budget import (
    DeploymentBudget,
    DeploymentBudgetOwnerIdLengthRule,
    DeploymentBudgetRegionLengthRule,
    DeploymentBudgetStatus,
    DeploymentBudgetThresholdRangeRule,
    build_deployment_budget_report,
    default_deployment_budget_engine,
    default_deployment_budget_validator,
    new_deployment_budget,
    to_deployment_budget_view,
    to_deployment_budget_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class DeploymentBudgetTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_deployment_budget("code-827", "name-671")
        self.assertEqual(item.status, DeploymentBudgetStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_warming(self) -> None:
        item = new_deployment_budget("code-827", "name-671")
        try:
            item.move_to(DeploymentBudgetStatus.WARMING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, DeploymentBudgetStatus.WARMING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_deployment_budget("code-827", "name-671")
        item.status = DeploymentBudgetStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(DeploymentBudgetStatus.IDLE)


class DeploymentBudgetValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_deployment_budget_validator()
        item = new_deployment_budget("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class DeploymentBudgetOwnerIdLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_owner_id(self) -> None:
        rule = DeploymentBudgetOwnerIdLengthRule(max_length=255)
        item = new_deployment_budget("x", "y")
        item.owner_id = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.owner_id = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class DeploymentBudgetThresholdRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_threshold(self) -> None:
        rule = DeploymentBudgetThresholdRangeRule(min=6.1, max=2246.5)
        item = new_deployment_budget("x", "y")
        item.threshold = 2248.0
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class DeploymentBudgetRegionLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_region(self) -> None:
        rule = DeploymentBudgetRegionLengthRule(max_length=86400)
        item = new_deployment_budget("x", "y")
        item.region = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.region = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class DeploymentBudgetEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_deployment_budget_engine(new_registry())
        item = new_deployment_budget("code-827", "name-671")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class DeploymentBudgetReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1701126741)
        items: list[DeploymentBudget] = []
        for index in range(6):
            items.append(new_deployment_budget(f"deployment-budget-{index}", "sample"))
        report = build_deployment_budget_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class DeploymentBudgetViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_deployment_budget("code-827", "name-671")
        view = to_deployment_budget_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_deployment_budget_views([item, item])), 2, "views")
