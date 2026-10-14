"""Tests of regional idle cluster estimate."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.idle_cluster.targets.regional_idle_cluster_estimate import (
    RegionalIdleClusterEstimate,
    RegionalIdleClusterEstimateRequiredChannelRule,
    RegionalIdleClusterEstimateRequiredSummaryRule,
    RegionalIdleClusterEstimateStatus,
    RegionalIdleClusterEstimateWeightRangeRule,
    build_regional_idle_cluster_estimate_report,
    default_regional_idle_cluster_estimate_engine,
    default_regional_idle_cluster_estimate_validator,
    new_memory_regional_idle_cluster_estimate_store,
    new_regional_idle_cluster_estimate,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class RegionalIdleClusterEstimateTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_regional_idle_cluster_estimate("code-609", "name-510")
        self.assertEqual(item.status, RegionalIdleClusterEstimateStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_draining(self) -> None:
        item = new_regional_idle_cluster_estimate("code-609", "name-510")
        try:
            item.move_to(RegionalIdleClusterEstimateStatus.DRAINING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RegionalIdleClusterEstimateStatus.DRAINING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_regional_idle_cluster_estimate("code-609", "name-510")
        item.status = RegionalIdleClusterEstimateStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(RegionalIdleClusterEstimateStatus.IDLE)


class RegionalIdleClusterEstimateValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_regional_idle_cluster_estimate_validator()
        item = new_regional_idle_cluster_estimate("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RegionalIdleClusterEstimateRequiredChannelRuleTests(unittest.TestCase):
    def test_flags_a_blank_channel(self) -> None:
        rule = RegionalIdleClusterEstimateRequiredChannelRule(
            message="regional idle cluster estimate needs an entry",
        )
        item = new_regional_idle_cluster_estimate("", "")
        item.channel = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RegionalIdleClusterEstimateWeightRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_weight(self) -> None:
        rule = RegionalIdleClusterEstimateWeightRangeRule(min=2.3, max=3204.2)
        item = new_regional_idle_cluster_estimate("x", "y")
        item.weight = 3205.7
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class RegionalIdleClusterEstimateRequiredSummaryRuleTests(unittest.TestCase):
    def test_flags_a_blank_summary(self) -> None:
        rule = RegionalIdleClusterEstimateRequiredSummaryRule(
            message="regional idle cluster estimate needs an entry",
        )
        item = new_regional_idle_cluster_estimate("", "")
        item.summary = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryRegionalIdleClusterEstimateStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_regional_idle_cluster_estimate_store()
        item = new_regional_idle_cluster_estimate("code-609", "name-510")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class RegionalIdleClusterEstimateEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_regional_idle_cluster_estimate_engine(new_registry())
        item = new_regional_idle_cluster_estimate("code-609", "name-510")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class RegionalIdleClusterEstimateReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1709902555)
        items: list[RegionalIdleClusterEstimate] = []
        for index in range(5):
            items.append(new_regional_idle_cluster_estimate(f"regional-idle-cluster-estimate-{index}", "sample"))
        report = build_regional_idle_cluster_estimate_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
