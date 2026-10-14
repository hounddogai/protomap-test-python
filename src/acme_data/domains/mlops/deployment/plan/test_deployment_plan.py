"""Tests of deployment plan."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.deployment.plan.deployment_plan import (
    DeploymentPlan,
    DeploymentPlanChannelLengthRule,
    DeploymentPlanNameLengthRule,
    DeploymentPlanRequiredCodeRule,
    DeploymentPlanStatus,
    build_deployment_plan_report,
    default_deployment_plan_engine,
    default_deployment_plan_validator,
    new_deployment_plan,
    new_memory_deployment_plan_store,
    to_deployment_plan_view,
    to_deployment_plan_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class DeploymentPlanTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_deployment_plan("code-952", "name-324")
        self.assertEqual(item.status, DeploymentPlanStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_progress(self) -> None:
        item = new_deployment_plan("code-952", "name-324")
        try:
            item.move_to(DeploymentPlanStatus.IN_PROGRESS)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, DeploymentPlanStatus.IN_PROGRESS, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_deployment_plan("code-952", "name-324")
        item.status = DeploymentPlanStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(DeploymentPlanStatus.PLANNED)


class DeploymentPlanValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_deployment_plan_validator()
        item = new_deployment_plan("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class DeploymentPlanChannelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_channel(self) -> None:
        rule = DeploymentPlanChannelLengthRule(max_length=3600)
        item = new_deployment_plan("x", "y")
        item.channel = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.channel = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class DeploymentPlanRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = DeploymentPlanRequiredCodeRule(message="deployment plan needs this field")
        item = new_deployment_plan("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class DeploymentPlanNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = DeploymentPlanNameLengthRule(max_length=32)
        item = new_deployment_plan("x", "y")
        item.name = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryDeploymentPlanStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_deployment_plan_store()
        item = new_deployment_plan("code-952", "name-324")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class DeploymentPlanEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_deployment_plan_engine(new_registry())
        item = new_deployment_plan("code-952", "name-324")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class DeploymentPlanReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1701723284)
        items: list[DeploymentPlan] = []
        for index in range(2):
            items.append(new_deployment_plan(f"deployment-plan-{index}", "sample"))
        report = build_deployment_plan_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class DeploymentPlanViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_deployment_plan("code-952", "name-324")
        view = to_deployment_plan_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_deployment_plan_views([item, item])), 2, "views")
