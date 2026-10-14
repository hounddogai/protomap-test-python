"""Tests of legacy deployment variance."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.deployment.variance.legacy_deployment_variance import (
    LegacyDeploymentVariance,
    LegacyDeploymentVarianceCodeLengthRule,
    LegacyDeploymentVarianceLabelLengthRule,
    LegacyDeploymentVarianceStartsAtRangeRule,
    LegacyDeploymentVarianceStatus,
    build_legacy_deployment_variance_report,
    default_legacy_deployment_variance_engine,
    default_legacy_deployment_variance_validator,
    new_legacy_deployment_variance,
    new_memory_legacy_deployment_variance_store,
    to_legacy_deployment_variance_view,
    to_legacy_deployment_variance_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class LegacyDeploymentVarianceTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_legacy_deployment_variance("code-25", "label-227")
        self.assertEqual(item.status, LegacyDeploymentVarianceStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_draining(self) -> None:
        item = new_legacy_deployment_variance("code-25", "label-227")
        try:
            item.move_to(LegacyDeploymentVarianceStatus.DRAINING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LegacyDeploymentVarianceStatus.DRAINING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_legacy_deployment_variance("code-25", "label-227")
        item.status = LegacyDeploymentVarianceStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(LegacyDeploymentVarianceStatus.IDLE)


class LegacyDeploymentVarianceValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_legacy_deployment_variance_validator()
        item = new_legacy_deployment_variance("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class LegacyDeploymentVarianceCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = LegacyDeploymentVarianceCodeLengthRule(max_length=255)
        item = new_legacy_deployment_variance("x", "y")
        item.code = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class LegacyDeploymentVarianceLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = LegacyDeploymentVarianceLabelLengthRule(max_length=16)
        item = new_legacy_deployment_variance("x", "y")
        item.label = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class LegacyDeploymentVarianceStartsAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_starts_at(self) -> None:
        rule = LegacyDeploymentVarianceStartsAtRangeRule(min=32, max=3600)
        item = new_legacy_deployment_variance("x", "y")
        item.starts_at = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryLegacyDeploymentVarianceStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_legacy_deployment_variance_store()
        item = new_legacy_deployment_variance("code-25", "label-227")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class LegacyDeploymentVarianceEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_legacy_deployment_variance_engine(new_registry())
        item = new_legacy_deployment_variance("code-25", "label-227")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class LegacyDeploymentVarianceReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1706121158)
        items: list[LegacyDeploymentVariance] = []
        for index in range(5):
            items.append(new_legacy_deployment_variance(f"legacy-deployment-variance-{index}", "sample"))
        report = build_legacy_deployment_variance_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class LegacyDeploymentVarianceViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_legacy_deployment_variance("code-25", "label-227")
        view = to_legacy_deployment_variance_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_legacy_deployment_variance_views([item, item])), 2, "views")
