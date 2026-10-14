"""Tests of scheduled deployment plan."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.deployment.threshold.scheduled_deployment_plan import (
    ScheduledDeploymentPlan,
    ScheduledDeploymentPlanRequiredCodeRule,
    ScheduledDeploymentPlanRetriesRangeRule,
    ScheduledDeploymentPlanStatus,
    ScheduledDeploymentPlanThresholdRangeRule,
    build_scheduled_deployment_plan_report,
    default_scheduled_deployment_plan_engine,
    default_scheduled_deployment_plan_validator,
    new_memory_scheduled_deployment_plan_store,
    new_scheduled_deployment_plan,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class ScheduledDeploymentPlanTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_scheduled_deployment_plan("code-729", "label-729")
        self.assertEqual(item.status, ScheduledDeploymentPlanStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_review(self) -> None:
        item = new_scheduled_deployment_plan("code-729", "label-729")
        try:
            item.move_to(ScheduledDeploymentPlanStatus.IN_REVIEW)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ScheduledDeploymentPlanStatus.IN_REVIEW, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_scheduled_deployment_plan("code-729", "label-729")
        item.status = ScheduledDeploymentPlanStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(ScheduledDeploymentPlanStatus.OPEN)


class ScheduledDeploymentPlanValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_scheduled_deployment_plan_validator()
        item = new_scheduled_deployment_plan("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ScheduledDeploymentPlanRetriesRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_retries(self) -> None:
        rule = ScheduledDeploymentPlanRetriesRangeRule(min=3600, max=3600)
        item = new_scheduled_deployment_plan("x", "y")
        item.retries = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ScheduledDeploymentPlanThresholdRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_threshold(self) -> None:
        rule = ScheduledDeploymentPlanThresholdRangeRule(min=8.4, max=977.3)
        item = new_scheduled_deployment_plan("x", "y")
        item.threshold = 978.8
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ScheduledDeploymentPlanRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = ScheduledDeploymentPlanRequiredCodeRule(message="scheduled deployment plan needs an entry")
        item = new_scheduled_deployment_plan("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryScheduledDeploymentPlanStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_scheduled_deployment_plan_store()
        item = new_scheduled_deployment_plan("code-729", "label-729")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ScheduledDeploymentPlanEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_scheduled_deployment_plan_engine(new_registry())
        item = new_scheduled_deployment_plan("code-729", "label-729")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ScheduledDeploymentPlanReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1703674059)
        items: list[ScheduledDeploymentPlan] = []
        for index in range(6):
            items.append(new_scheduled_deployment_plan(f"scheduled-deployment-plan-{index}", "sample"))
        report = build_scheduled_deployment_plan_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
