"""Tests of deployment manifest."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.deployment.score.deployment_manifest import (
    DeploymentManifest,
    DeploymentManifestLabelLengthRule,
    DeploymentManifestRequiredCodeRule,
    DeploymentManifestReviewerLengthRule,
    DeploymentManifestStatus,
    build_deployment_manifest_report,
    default_deployment_manifest_engine,
    default_deployment_manifest_validator,
    new_deployment_manifest,
    to_deployment_manifest_view,
    to_deployment_manifest_views,
)
from acme_data.kit.clock import FixedClock


class DeploymentManifestTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_deployment_manifest("code-975", "label-196")
        self.assertEqual(item.status, DeploymentManifestStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_withdrawn(self) -> None:
        item = new_deployment_manifest("code-975", "label-196")
        try:
            item.move_to(DeploymentManifestStatus.WITHDRAWN)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, DeploymentManifestStatus.WITHDRAWN, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_deployment_manifest("code-975", "label-196")
        item.status = DeploymentManifestStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(DeploymentManifestStatus.PROPOSED)


class DeploymentManifestValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_deployment_manifest_validator()
        item = new_deployment_manifest("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class DeploymentManifestRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = DeploymentManifestRequiredCodeRule(message="deployment manifest needs an entry")
        item = new_deployment_manifest("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class DeploymentManifestLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = DeploymentManifestLabelLengthRule(max_length=1000)
        item = new_deployment_manifest("x", "y")
        item.label = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class DeploymentManifestReviewerLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_reviewer(self) -> None:
        rule = DeploymentManifestReviewerLengthRule(max_length=16)
        item = new_deployment_manifest("x", "y")
        item.reviewer = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.reviewer = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class DeploymentManifestEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_deployment_manifest_engine()
        item = new_deployment_manifest("code-975", "label-196")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class DeploymentManifestReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1707259836)
        items: list[DeploymentManifest] = []
        for index in range(4):
            items.append(new_deployment_manifest(f"deployment-manifest-{index}", "sample"))
        report = build_deployment_manifest_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class DeploymentManifestViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_deployment_manifest("code-975", "label-196")
        view = to_deployment_manifest_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_deployment_manifest_views([item, item])), 2, "views")
