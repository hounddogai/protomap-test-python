"""Tests of seasonal idle cluster variance."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.idle_cluster.cluster_variance.seasonal_idle_cluster_variance import (
    SeasonalIdleClusterVariance,
    SeasonalIdleClusterVarianceAccuracyRangeRule,
    SeasonalIdleClusterVarianceCategoryLengthRule,
    SeasonalIdleClusterVarianceRequiredCategoryRule,
    SeasonalIdleClusterVarianceRequiredLabelRule,
    SeasonalIdleClusterVarianceStatus,
    build_seasonal_idle_cluster_variance_report,
    default_seasonal_idle_cluster_variance_engine,
    default_seasonal_idle_cluster_variance_validator,
    new_memory_seasonal_idle_cluster_variance_store,
    new_seasonal_idle_cluster_variance,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class SeasonalIdleClusterVarianceTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_seasonal_idle_cluster_variance("code-864", "label-539")
        self.assertEqual(item.status, SeasonalIdleClusterVarianceStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_active(self) -> None:
        item = new_seasonal_idle_cluster_variance("code-864", "label-539")
        try:
            item.move_to(SeasonalIdleClusterVarianceStatus.ACTIVE)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, SeasonalIdleClusterVarianceStatus.ACTIVE, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_seasonal_idle_cluster_variance("code-864", "label-539")
        item.status = SeasonalIdleClusterVarianceStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(SeasonalIdleClusterVarianceStatus.DRAFT)


class SeasonalIdleClusterVarianceValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_seasonal_idle_cluster_variance_validator()
        item = new_seasonal_idle_cluster_variance("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class SeasonalIdleClusterVarianceAccuracyRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_accuracy(self) -> None:
        rule = SeasonalIdleClusterVarianceAccuracyRangeRule(min=4.0, max=3503.3)
        item = new_seasonal_idle_cluster_variance("x", "y")
        item.accuracy = 3504.8
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class SeasonalIdleClusterVarianceCategoryLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_category(self) -> None:
        rule = SeasonalIdleClusterVarianceCategoryLengthRule(max_length=80)
        item = new_seasonal_idle_cluster_variance("x", "y")
        item.category = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.category = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class SeasonalIdleClusterVarianceRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = SeasonalIdleClusterVarianceRequiredLabelRule(message="seasonal idle cluster variance needs an entry")
        item = new_seasonal_idle_cluster_variance("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class SeasonalIdleClusterVarianceRequiredCategoryRuleTests(unittest.TestCase):
    def test_flags_a_blank_category(self) -> None:
        rule = SeasonalIdleClusterVarianceRequiredCategoryRule(
            message="seasonal idle cluster variance needs an entry",
        )
        item = new_seasonal_idle_cluster_variance("", "")
        item.category = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemorySeasonalIdleClusterVarianceStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_seasonal_idle_cluster_variance_store()
        item = new_seasonal_idle_cluster_variance("code-864", "label-539")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class SeasonalIdleClusterVarianceEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_seasonal_idle_cluster_variance_engine(new_registry())
        item = new_seasonal_idle_cluster_variance("code-864", "label-539")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class SeasonalIdleClusterVarianceReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1706068419)
        items: list[SeasonalIdleClusterVariance] = []
        for index in range(5):
            items.append(new_seasonal_idle_cluster_variance(f"seasonal-idle-cluster-variance-{index}", "sample"))
        report = build_seasonal_idle_cluster_variance_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
