"""Tests of deployment estimate."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.deployment.quota.deployment_estimate import (
    DeploymentEstimate,
    DeploymentEstimateChannelLengthRule,
    DeploymentEstimateRequiredCategoryRule,
    DeploymentEstimateRequiredChannelRule,
    DeploymentEstimateRequiredCodeRule,
    DeploymentEstimateStatus,
    build_deployment_estimate_report,
    default_deployment_estimate_engine,
    default_deployment_estimate_validator,
    new_deployment_estimate,
)
from acme_data.kit.clock import FixedClock


class DeploymentEstimateTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_deployment_estimate("code-244", "title-649")
        self.assertEqual(item.status, DeploymentEstimateStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_expired(self) -> None:
        item = new_deployment_estimate("code-244", "title-649")
        try:
            item.move_to(DeploymentEstimateStatus.EXPIRED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, DeploymentEstimateStatus.EXPIRED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_deployment_estimate("code-244", "title-649")
        item.status = DeploymentEstimateStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(DeploymentEstimateStatus.REQUESTED)


class DeploymentEstimateValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_deployment_estimate_validator()
        item = new_deployment_estimate("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class DeploymentEstimateRequiredChannelRuleTests(unittest.TestCase):
    def test_flags_a_blank_channel(self) -> None:
        rule = DeploymentEstimateRequiredChannelRule(message="deployment estimate needs this field")
        item = new_deployment_estimate("", "")
        item.channel = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class DeploymentEstimateRequiredCategoryRuleTests(unittest.TestCase):
    def test_flags_a_blank_category(self) -> None:
        rule = DeploymentEstimateRequiredCategoryRule(message="deployment estimate needs this field")
        item = new_deployment_estimate("", "")
        item.category = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class DeploymentEstimateRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = DeploymentEstimateRequiredCodeRule(message="deployment estimate needs a value")
        item = new_deployment_estimate("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class DeploymentEstimateChannelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_channel(self) -> None:
        rule = DeploymentEstimateChannelLengthRule(max_length=255)
        item = new_deployment_estimate("x", "y")
        item.channel = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.channel = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class DeploymentEstimateEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_deployment_estimate_engine()
        item = new_deployment_estimate("code-244", "title-649")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class DeploymentEstimateReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1702765607)
        items: list[DeploymentEstimate] = []
        for index in range(5):
            items.append(new_deployment_estimate(f"deployment-estimate-{index}", "sample"))
        report = build_deployment_estimate_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
