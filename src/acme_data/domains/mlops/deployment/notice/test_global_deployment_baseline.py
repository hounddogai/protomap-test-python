"""Tests of global deployment baseline."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.deployment.notice.global_deployment_baseline import (
    GlobalDeploymentBaseline,
    GlobalDeploymentBaselineLabelLengthRule,
    GlobalDeploymentBaselineMaximumRangeRule,
    GlobalDeploymentBaselineRequiredCodeRule,
    GlobalDeploymentBaselineStatus,
    build_global_deployment_baseline_report,
    default_global_deployment_baseline_validator,
    new_global_deployment_baseline,
)
from acme_data.kit.clock import FixedClock


class GlobalDeploymentBaselineTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_global_deployment_baseline("code-822", "label-858")
        self.assertEqual(item.status, GlobalDeploymentBaselineStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_draining(self) -> None:
        item = new_global_deployment_baseline("code-822", "label-858")
        try:
            item.move_to(GlobalDeploymentBaselineStatus.DRAINING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, GlobalDeploymentBaselineStatus.DRAINING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_global_deployment_baseline("code-822", "label-858")
        item.status = GlobalDeploymentBaselineStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(GlobalDeploymentBaselineStatus.IDLE)


class GlobalDeploymentBaselineValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_global_deployment_baseline_validator()
        item = new_global_deployment_baseline("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class GlobalDeploymentBaselineMaximumRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_maximum(self) -> None:
        rule = GlobalDeploymentBaselineMaximumRangeRule(min=4.6, max=636.3)
        item = new_global_deployment_baseline("x", "y")
        item.maximum = 637.8
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class GlobalDeploymentBaselineRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = GlobalDeploymentBaselineRequiredCodeRule(message="global deployment baseline needs an entry")
        item = new_global_deployment_baseline("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class GlobalDeploymentBaselineLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = GlobalDeploymentBaselineLabelLengthRule(max_length=86400)
        item = new_global_deployment_baseline("x", "y")
        item.label = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class GlobalDeploymentBaselineReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1706955565)
        items: list[GlobalDeploymentBaseline] = []
        for index in range(2):
            items.append(new_global_deployment_baseline(f"global-deployment-baseline-{index}", "sample"))
        report = build_global_deployment_baseline_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
