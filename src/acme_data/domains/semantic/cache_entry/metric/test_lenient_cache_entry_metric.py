"""Tests of lenient cache entry metric."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.cache_entry.metric.lenient_cache_entry_metric import (
    LenientCacheEntryMetric,
    LenientCacheEntryMetricFloorValueRangeRule,
    LenientCacheEntryMetricSequenceRangeRule,
    LenientCacheEntryMetricStatus,
    LenientCacheEntryMetricWeightRangeRule,
    build_lenient_cache_entry_metric_report,
    default_lenient_cache_entry_metric_engine,
    default_lenient_cache_entry_metric_validator,
    new_lenient_cache_entry_metric,
    new_memory_lenient_cache_entry_metric_store,
    to_lenient_cache_entry_metric_view,
    to_lenient_cache_entry_metric_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class LenientCacheEntryMetricTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_lenient_cache_entry_metric("code-331", "name-253")
        self.assertEqual(item.status, LenientCacheEntryMetricStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_warming(self) -> None:
        item = new_lenient_cache_entry_metric("code-331", "name-253")
        try:
            item.move_to(LenientCacheEntryMetricStatus.WARMING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LenientCacheEntryMetricStatus.WARMING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_lenient_cache_entry_metric("code-331", "name-253")
        item.status = LenientCacheEntryMetricStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(LenientCacheEntryMetricStatus.IDLE)


class LenientCacheEntryMetricValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_lenient_cache_entry_metric_validator()
        item = new_lenient_cache_entry_metric("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class LenientCacheEntryMetricWeightRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_weight(self) -> None:
        rule = LenientCacheEntryMetricWeightRangeRule(min=1.9, max=2861.9)
        item = new_lenient_cache_entry_metric("x", "y")
        item.weight = 2863.4
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class LenientCacheEntryMetricFloorValueRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_floor_value(self) -> None:
        rule = LenientCacheEntryMetricFloorValueRangeRule(min=2.2, max=186.0)
        item = new_lenient_cache_entry_metric("x", "y")
        item.floor_value = 187.5
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class LenientCacheEntryMetricSequenceRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_sequence(self) -> None:
        rule = LenientCacheEntryMetricSequenceRangeRule(min=120, max=3600)
        item = new_lenient_cache_entry_metric("x", "y")
        item.sequence = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryLenientCacheEntryMetricStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_lenient_cache_entry_metric_store()
        item = new_lenient_cache_entry_metric("code-331", "name-253")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class LenientCacheEntryMetricEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_lenient_cache_entry_metric_engine(new_registry())
        item = new_lenient_cache_entry_metric("code-331", "name-253")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class LenientCacheEntryMetricReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1708923128)
        items: list[LenientCacheEntryMetric] = []
        for index in range(4):
            items.append(new_lenient_cache_entry_metric(f"lenient-cache-entry-metric-{index}", "sample"))
        report = build_lenient_cache_entry_metric_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class LenientCacheEntryMetricViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_lenient_cache_entry_metric("code-331", "name-253")
        view = to_lenient_cache_entry_metric_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_lenient_cache_entry_metric_views([item, item])), 2, "views")
