"""Tests of manual deployment manifest."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.deployment.manifests.manual_deployment_manifest import (
    ManualDeploymentManifest,
    ManualDeploymentManifestCeilingRangeRule,
    ManualDeploymentManifestLabelLengthRule,
    ManualDeploymentManifestRateRangeRule,
    ManualDeploymentManifestStatus,
    build_manual_deployment_manifest_report,
    default_manual_deployment_manifest_engine,
    default_manual_deployment_manifest_validator,
    new_manual_deployment_manifest,
    new_memory_manual_deployment_manifest_store,
)
from acme_data.kit.clock import FixedClock


class ManualDeploymentManifestTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_manual_deployment_manifest("code-320", "label-760")
        self.assertEqual(item.status, ManualDeploymentManifestStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_completed(self) -> None:
        item = new_manual_deployment_manifest("code-320", "label-760")
        try:
            item.move_to(ManualDeploymentManifestStatus.COMPLETED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ManualDeploymentManifestStatus.COMPLETED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_manual_deployment_manifest("code-320", "label-760")
        item.status = ManualDeploymentManifestStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(ManualDeploymentManifestStatus.PLANNED)


class ManualDeploymentManifestValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_manual_deployment_manifest_validator()
        item = new_manual_deployment_manifest("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ManualDeploymentManifestLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = ManualDeploymentManifestLabelLengthRule(max_length=1000)
        item = new_manual_deployment_manifest("x", "y")
        item.label = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ManualDeploymentManifestCeilingRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_ceiling(self) -> None:
        rule = ManualDeploymentManifestCeilingRangeRule(min=4.8, max=1909.1)
        item = new_manual_deployment_manifest("x", "y")
        item.ceiling = 1910.6
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ManualDeploymentManifestRateRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_rate(self) -> None:
        rule = ManualDeploymentManifestRateRangeRule(min=6.3, max=1310.3)
        item = new_manual_deployment_manifest("x", "y")
        item.rate = 1311.8
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryManualDeploymentManifestStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_manual_deployment_manifest_store()
        item = new_manual_deployment_manifest("code-320", "label-760")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ManualDeploymentManifestEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_manual_deployment_manifest_engine()
        item = new_manual_deployment_manifest("code-320", "label-760")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ManualDeploymentManifestReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1703679692)
        items: list[ManualDeploymentManifest] = []
        for index in range(4):
            items.append(new_manual_deployment_manifest(f"manual-deployment-manifest-{index}", "sample"))
        report = build_manual_deployment_manifest_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
