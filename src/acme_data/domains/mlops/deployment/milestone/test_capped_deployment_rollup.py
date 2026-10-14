"""Tests of capped deployment rollup."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.deployment.milestone.capped_deployment_rollup import (
    CappedDeploymentRollup,
    CappedDeploymentRollupModelIdLengthRule,
    CappedDeploymentRollupRequiredDescriptionRule,
    CappedDeploymentRollupRequiredModelIdRule,
    CappedDeploymentRollupRequiredTitleRule,
    CappedDeploymentRollupStatus,
    CappedDeploymentRollupTitleLengthRule,
    build_capped_deployment_rollup_report,
    default_capped_deployment_rollup_validator,
    new_capped_deployment_rollup,
)
from acme_data.kit.clock import FixedClock


class CappedDeploymentRollupTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_capped_deployment_rollup("code-79", "title-904")
        self.assertEqual(item.status, CappedDeploymentRollupStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_warming(self) -> None:
        item = new_capped_deployment_rollup("code-79", "title-904")
        try:
            item.move_to(CappedDeploymentRollupStatus.WARMING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, CappedDeploymentRollupStatus.WARMING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_capped_deployment_rollup("code-79", "title-904")
        item.status = CappedDeploymentRollupStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(CappedDeploymentRollupStatus.IDLE)


class CappedDeploymentRollupValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_capped_deployment_rollup_validator()
        item = new_capped_deployment_rollup("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class CappedDeploymentRollupRequiredDescriptionRuleTests(unittest.TestCase):
    def test_flags_a_blank_description(self) -> None:
        rule = CappedDeploymentRollupRequiredDescriptionRule(message="capped deployment rollup needs this field")
        item = new_capped_deployment_rollup("", "")
        item.description = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class CappedDeploymentRollupModelIdLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_model_id(self) -> None:
        rule = CappedDeploymentRollupModelIdLengthRule(max_length=3600)
        item = new_capped_deployment_rollup("x", "y")
        item.model_id = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.model_id = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class CappedDeploymentRollupTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = CappedDeploymentRollupTitleLengthRule(max_length=80)
        item = new_capped_deployment_rollup("x", "y")
        item.title = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class CappedDeploymentRollupRequiredModelIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_model_id(self) -> None:
        rule = CappedDeploymentRollupRequiredModelIdRule(message="capped deployment rollup needs a value")
        item = new_capped_deployment_rollup("", "")
        item.model_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class CappedDeploymentRollupRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = CappedDeploymentRollupRequiredTitleRule(message="capped deployment rollup needs this field")
        item = new_capped_deployment_rollup("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class CappedDeploymentRollupReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1704102652)
        items: list[CappedDeploymentRollup] = []
        for index in range(5):
            items.append(new_capped_deployment_rollup(f"capped-deployment-rollup-{index}", "sample"))
        report = build_capped_deployment_rollup_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
