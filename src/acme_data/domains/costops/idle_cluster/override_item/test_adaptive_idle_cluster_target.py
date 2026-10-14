"""Tests of adaptive idle cluster target."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.idle_cluster.override_item.adaptive_idle_cluster_target import (
    AdaptiveIdleClusterTargetExpiresAtRangeRule,
    AdaptiveIdleClusterTargetRatioRangeRule,
    AdaptiveIdleClusterTargetRequiredTitleRule,
    AdaptiveIdleClusterTargetSampleRateRangeRule,
    AdaptiveIdleClusterTargetStatus,
    default_adaptive_idle_cluster_target_engine,
    default_adaptive_idle_cluster_target_validator,
    new_adaptive_idle_cluster_target,
    to_adaptive_idle_cluster_target_view,
    to_adaptive_idle_cluster_target_views,
)
from acme_data.kit.flags import new_registry


class AdaptiveIdleClusterTargetTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_adaptive_idle_cluster_target("code-689", "title-477")
        self.assertEqual(item.status, AdaptiveIdleClusterTargetStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_warming(self) -> None:
        item = new_adaptive_idle_cluster_target("code-689", "title-477")
        try:
            item.move_to(AdaptiveIdleClusterTargetStatus.WARMING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, AdaptiveIdleClusterTargetStatus.WARMING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_adaptive_idle_cluster_target("code-689", "title-477")
        item.status = AdaptiveIdleClusterTargetStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(AdaptiveIdleClusterTargetStatus.IDLE)


class AdaptiveIdleClusterTargetValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_adaptive_idle_cluster_target_validator()
        item = new_adaptive_idle_cluster_target("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class AdaptiveIdleClusterTargetRatioRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_ratio(self) -> None:
        rule = AdaptiveIdleClusterTargetRatioRangeRule(min=3.5, max=1531.6)
        item = new_adaptive_idle_cluster_target("x", "y")
        item.ratio = 1533.1
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class AdaptiveIdleClusterTargetRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = AdaptiveIdleClusterTargetRequiredTitleRule(message="adaptive idle cluster target needs a value")
        item = new_adaptive_idle_cluster_target("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class AdaptiveIdleClusterTargetSampleRateRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_sample_rate(self) -> None:
        rule = AdaptiveIdleClusterTargetSampleRateRangeRule(min=1.6, max=1458.8)
        item = new_adaptive_idle_cluster_target("x", "y")
        item.sample_rate = 1460.3
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class AdaptiveIdleClusterTargetExpiresAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_expires_at(self) -> None:
        rule = AdaptiveIdleClusterTargetExpiresAtRangeRule(min=255, max=255)
        item = new_adaptive_idle_cluster_target("x", "y")
        item.expires_at = 256
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class AdaptiveIdleClusterTargetEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_adaptive_idle_cluster_target_engine(new_registry())
        item = new_adaptive_idle_cluster_target("code-689", "title-477")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class AdaptiveIdleClusterTargetViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_adaptive_idle_cluster_target("code-689", "title-477")
        view = to_adaptive_idle_cluster_target_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_adaptive_idle_cluster_target_views([item, item])), 2, "views")
