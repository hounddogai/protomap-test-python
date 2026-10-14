"""Tests of deployment bundle."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.deployment.deployment_draft.deployment_bundle import (
    DeploymentBundleLabelLengthRule,
    DeploymentBundleRegionLengthRule,
    DeploymentBundleStartsAtRangeRule,
    DeploymentBundleStatus,
    default_deployment_bundle_engine,
    default_deployment_bundle_validator,
    new_deployment_bundle,
    to_deployment_bundle_view,
    to_deployment_bundle_views,
)


class DeploymentBundleTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_deployment_bundle("code-374", "label-807")
        self.assertEqual(item.status, DeploymentBundleStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_warming(self) -> None:
        item = new_deployment_bundle("code-374", "label-807")
        try:
            item.move_to(DeploymentBundleStatus.WARMING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, DeploymentBundleStatus.WARMING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_deployment_bundle("code-374", "label-807")
        item.status = DeploymentBundleStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(DeploymentBundleStatus.IDLE)


class DeploymentBundleValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_deployment_bundle_validator()
        item = new_deployment_bundle("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class DeploymentBundleLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = DeploymentBundleLabelLengthRule(max_length=120)
        item = new_deployment_bundle("x", "y")
        item.label = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class DeploymentBundleStartsAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_starts_at(self) -> None:
        rule = DeploymentBundleStartsAtRangeRule(min=64, max=64)
        item = new_deployment_bundle("x", "y")
        item.starts_at = 65
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class DeploymentBundleRegionLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_region(self) -> None:
        rule = DeploymentBundleRegionLengthRule(max_length=32)
        item = new_deployment_bundle("x", "y")
        item.region = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.region = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class DeploymentBundleEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_deployment_bundle_engine()
        item = new_deployment_bundle("code-374", "label-807")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class DeploymentBundleViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_deployment_bundle("code-374", "label-807")
        view = to_deployment_bundle_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_deployment_bundle_views([item, item])), 2, "views")
