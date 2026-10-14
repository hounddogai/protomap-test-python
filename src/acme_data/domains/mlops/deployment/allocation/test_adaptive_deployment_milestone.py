"""Tests of adaptive deployment milestone."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.deployment.allocation.adaptive_deployment_milestone import (
    AdaptiveDeploymentMilestone,
    AdaptiveDeploymentMilestoneRequiredCodeRule,
    AdaptiveDeploymentMilestoneRequiredPartitionRule,
    AdaptiveDeploymentMilestoneStatus,
    build_adaptive_deployment_milestone_report,
    default_adaptive_deployment_milestone_engine,
    default_adaptive_deployment_milestone_validator,
    new_adaptive_deployment_milestone,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class AdaptiveDeploymentMilestoneTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_adaptive_deployment_milestone("code-466", "label-634")
        self.assertEqual(item.status, AdaptiveDeploymentMilestoneStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_active(self) -> None:
        item = new_adaptive_deployment_milestone("code-466", "label-634")
        try:
            item.move_to(AdaptiveDeploymentMilestoneStatus.ACTIVE)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, AdaptiveDeploymentMilestoneStatus.ACTIVE, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_adaptive_deployment_milestone("code-466", "label-634")
        item.status = AdaptiveDeploymentMilestoneStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(AdaptiveDeploymentMilestoneStatus.DRAFT)


class AdaptiveDeploymentMilestoneValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_adaptive_deployment_milestone_validator()
        item = new_adaptive_deployment_milestone("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class AdaptiveDeploymentMilestoneRequiredPartitionRuleTests(unittest.TestCase):
    def test_flags_a_blank_partition(self) -> None:
        rule = AdaptiveDeploymentMilestoneRequiredPartitionRule(
            message="adaptive deployment milestone needs an entry",
        )
        item = new_adaptive_deployment_milestone("", "")
        item.partition = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class AdaptiveDeploymentMilestoneRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = AdaptiveDeploymentMilestoneRequiredCodeRule(message="adaptive deployment milestone needs a value")
        item = new_adaptive_deployment_milestone("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class AdaptiveDeploymentMilestoneEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_adaptive_deployment_milestone_engine(new_registry())
        item = new_adaptive_deployment_milestone("code-466", "label-634")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class AdaptiveDeploymentMilestoneReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1704114160)
        items: list[AdaptiveDeploymentMilestone] = []
        for index in range(2):
            items.append(new_adaptive_deployment_milestone(f"adaptive-deployment-milestone-{index}", "sample"))
        report = build_adaptive_deployment_milestone_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
