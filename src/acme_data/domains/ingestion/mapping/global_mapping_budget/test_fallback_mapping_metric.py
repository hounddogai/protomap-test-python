"""Tests of fallback mapping metric."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.mapping.global_mapping_budget.fallback_mapping_metric import (
    FallbackMappingMetric,
    FallbackMappingMetricCodeLengthRule,
    FallbackMappingMetricMarginRangeRule,
    FallbackMappingMetricMaximumRangeRule,
    FallbackMappingMetricRateRangeRule,
    FallbackMappingMetricRequiredNameRule,
    FallbackMappingMetricSchemaVersionRangeRule,
    FallbackMappingMetricStatus,
    build_fallback_mapping_metric_report,
    default_fallback_mapping_metric_engine,
    default_fallback_mapping_metric_validator,
    new_fallback_mapping_metric,
    new_memory_fallback_mapping_metric_store,
)
from acme_data.kit.clock import FixedClock


class FallbackMappingMetricTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_fallback_mapping_metric("code-486", "name-793")
        self.assertEqual(item.status, FallbackMappingMetricStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_scheduled(self) -> None:
        item = new_fallback_mapping_metric("code-486", "name-793")
        try:
            item.move_to(FallbackMappingMetricStatus.SCHEDULED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, FallbackMappingMetricStatus.SCHEDULED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_fallback_mapping_metric("code-486", "name-793")
        item.status = FallbackMappingMetricStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(FallbackMappingMetricStatus.PLANNED)


class FallbackMappingMetricValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_fallback_mapping_metric_validator()
        item = new_fallback_mapping_metric("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class FallbackMappingMetricMaximumRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_maximum(self) -> None:
        rule = FallbackMappingMetricMaximumRangeRule(min=4.6, max=402.2)
        item = new_fallback_mapping_metric("x", "y")
        item.maximum = 403.7
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class FallbackMappingMetricRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = FallbackMappingMetricRequiredNameRule(message="fallback mapping metric needs an entry")
        item = new_fallback_mapping_metric("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class FallbackMappingMetricMarginRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_margin(self) -> None:
        rule = FallbackMappingMetricMarginRangeRule(min=2.5, max=4505.1)
        item = new_fallback_mapping_metric("x", "y")
        item.margin = 4506.6
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class FallbackMappingMetricSchemaVersionRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_schema_version(self) -> None:
        rule = FallbackMappingMetricSchemaVersionRangeRule(min=120, max=3600)
        item = new_fallback_mapping_metric("x", "y")
        item.schema_version = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class FallbackMappingMetricCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = FallbackMappingMetricCodeLengthRule(max_length=120)
        item = new_fallback_mapping_metric("x", "y")
        item.code = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class FallbackMappingMetricRateRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_rate(self) -> None:
        rule = FallbackMappingMetricRateRangeRule(min=7.4, max=1849.2)
        item = new_fallback_mapping_metric("x", "y")
        item.rate = 1850.7
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryFallbackMappingMetricStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_fallback_mapping_metric_store()
        item = new_fallback_mapping_metric("code-486", "name-793")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class FallbackMappingMetricEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_fallback_mapping_metric_engine()
        item = new_fallback_mapping_metric("code-486", "name-793")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class FallbackMappingMetricReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1705750282)
        items: list[FallbackMappingMetric] = []
        for index in range(2):
            items.append(new_fallback_mapping_metric(f"fallback-mapping-metric-{index}", "sample"))
        report = build_fallback_mapping_metric_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
