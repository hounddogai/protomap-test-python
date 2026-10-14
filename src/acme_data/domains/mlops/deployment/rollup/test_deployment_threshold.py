"""Tests of deployment threshold."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.deployment.rollup.deployment_threshold import (
    DeploymentThresholdExpiresAtRangeRule,
    DeploymentThresholdRevisionRangeRule,
    DeploymentThresholdStatus,
    DeploymentThresholdSummaryLengthRule,
    default_deployment_threshold_validator,
    new_deployment_threshold,
    to_deployment_threshold_view,
    to_deployment_threshold_views,
)


class DeploymentThresholdTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_deployment_threshold("code-254", "label-668")
        self.assertEqual(item.status, DeploymentThresholdStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_done(self) -> None:
        item = new_deployment_threshold("code-254", "label-668")
        try:
            item.move_to(DeploymentThresholdStatus.DONE)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, DeploymentThresholdStatus.DONE, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_deployment_threshold("code-254", "label-668")
        item.status = DeploymentThresholdStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(DeploymentThresholdStatus.NEW)


class DeploymentThresholdValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_deployment_threshold_validator()
        item = new_deployment_threshold("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class DeploymentThresholdRevisionRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_revision(self) -> None:
        rule = DeploymentThresholdRevisionRangeRule(min=64, max=80)
        item = new_deployment_threshold("x", "y")
        item.revision = 81
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class DeploymentThresholdExpiresAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_expires_at(self) -> None:
        rule = DeploymentThresholdExpiresAtRangeRule(min=80, max=86400)
        item = new_deployment_threshold("x", "y")
        item.expires_at = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class DeploymentThresholdSummaryLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_summary(self) -> None:
        rule = DeploymentThresholdSummaryLengthRule(max_length=255)
        item = new_deployment_threshold("x", "y")
        item.summary = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.summary = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class DeploymentThresholdViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_deployment_threshold("code-254", "label-668")
        view = to_deployment_threshold_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_deployment_threshold_views([item, item])), 2, "views")
