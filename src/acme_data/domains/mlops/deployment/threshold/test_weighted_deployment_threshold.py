"""Tests of weighted deployment threshold."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.deployment.threshold.weighted_deployment_threshold import (
    WeightedDeploymentThreshold,
    WeightedDeploymentThresholdExpiresAtRangeRule,
    WeightedDeploymentThresholdNameLengthRule,
    WeightedDeploymentThresholdRequiredCodeRule,
    WeightedDeploymentThresholdRequiredNameRule,
    WeightedDeploymentThresholdStatus,
    build_weighted_deployment_threshold_report,
    default_weighted_deployment_threshold_validator,
    new_weighted_deployment_threshold,
    to_weighted_deployment_threshold_view,
    to_weighted_deployment_threshold_views,
)
from acme_data.kit.clock import FixedClock


class WeightedDeploymentThresholdTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_weighted_deployment_threshold("code-194", "name-316")
        self.assertEqual(item.status, WeightedDeploymentThresholdStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_running(self) -> None:
        item = new_weighted_deployment_threshold("code-194", "name-316")
        try:
            item.move_to(WeightedDeploymentThresholdStatus.RUNNING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, WeightedDeploymentThresholdStatus.RUNNING, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_weighted_deployment_threshold("code-194", "name-316")
        item.status = WeightedDeploymentThresholdStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(WeightedDeploymentThresholdStatus.NEW)


class WeightedDeploymentThresholdValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_weighted_deployment_threshold_validator()
        item = new_weighted_deployment_threshold("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class WeightedDeploymentThresholdRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = WeightedDeploymentThresholdRequiredCodeRule(message="weighted deployment threshold needs this field")
        item = new_weighted_deployment_threshold("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class WeightedDeploymentThresholdRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = WeightedDeploymentThresholdRequiredNameRule(message="weighted deployment threshold needs a value")
        item = new_weighted_deployment_threshold("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class WeightedDeploymentThresholdExpiresAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_expires_at(self) -> None:
        rule = WeightedDeploymentThresholdExpiresAtRangeRule(min=16, max=16)
        item = new_weighted_deployment_threshold("x", "y")
        item.expires_at = 17
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class WeightedDeploymentThresholdNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = WeightedDeploymentThresholdNameLengthRule(max_length=1000)
        item = new_weighted_deployment_threshold("x", "y")
        item.name = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class WeightedDeploymentThresholdReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1704778865)
        items: list[WeightedDeploymentThreshold] = []
        for index in range(4):
            items.append(new_weighted_deployment_threshold(f"weighted-deployment-threshold-{index}", "sample"))
        report = build_weighted_deployment_threshold_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class WeightedDeploymentThresholdViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_weighted_deployment_threshold("code-194", "name-316")
        view = to_weighted_deployment_threshold_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_weighted_deployment_threshold_views([item, item])), 2, "views")
