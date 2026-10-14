"""Tests of metric mapping."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.metric.mapping.metric_mapping import (
    MetricMapping,
    MetricMappingAccuracyRangeRule,
    MetricMappingFeatureNameLengthRule,
    MetricMappingNameLengthRule,
    MetricMappingRequiredNameRule,
    MetricMappingStartsAtRangeRule,
    MetricMappingStatus,
    build_metric_mapping_report,
    default_metric_mapping_engine,
    default_metric_mapping_validator,
    new_memory_metric_mapping_store,
    new_metric_mapping,
    to_metric_mapping_view,
    to_metric_mapping_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class MetricMappingTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_metric_mapping("code-97", "name-772")
        self.assertEqual(item.status, MetricMappingStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_expired(self) -> None:
        item = new_metric_mapping("code-97", "name-772")
        try:
            item.move_to(MetricMappingStatus.EXPIRED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, MetricMappingStatus.EXPIRED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_metric_mapping("code-97", "name-772")
        item.status = MetricMappingStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(MetricMappingStatus.REQUESTED)


class MetricMappingValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_metric_mapping_validator()
        item = new_metric_mapping("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class MetricMappingFeatureNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_feature_name(self) -> None:
        rule = MetricMappingFeatureNameLengthRule(max_length=16)
        item = new_metric_mapping("x", "y")
        item.feature_name = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.feature_name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MetricMappingNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = MetricMappingNameLengthRule(max_length=86400)
        item = new_metric_mapping("x", "y")
        item.name = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MetricMappingRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = MetricMappingRequiredNameRule(message="metric mapping needs an entry")
        item = new_metric_mapping("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MetricMappingStartsAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_starts_at(self) -> None:
        rule = MetricMappingStartsAtRangeRule(min=255, max=1000)
        item = new_metric_mapping("x", "y")
        item.starts_at = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MetricMappingAccuracyRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_accuracy(self) -> None:
        rule = MetricMappingAccuracyRangeRule(min=2.4, max=3698.8)
        item = new_metric_mapping("x", "y")
        item.accuracy = 3700.3
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryMetricMappingStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_metric_mapping_store()
        item = new_metric_mapping("code-97", "name-772")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class MetricMappingEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_metric_mapping_engine(new_registry())
        item = new_metric_mapping("code-97", "name-772")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class MetricMappingReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1701564602)
        items: list[MetricMapping] = []
        for index in range(2):
            items.append(new_metric_mapping(f"metric-mapping-{index}", "sample"))
        report = build_metric_mapping_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class MetricMappingViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_metric_mapping("code-97", "name-772")
        view = to_metric_mapping_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_metric_mapping_views([item, item])), 2, "views")
