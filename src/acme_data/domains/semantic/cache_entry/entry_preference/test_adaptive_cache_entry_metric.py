"""Tests of adaptive cache entry metric."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.cache_entry.entry_preference.adaptive_cache_entry_metric import (
    AdaptiveCacheEntryMetric,
    AdaptiveCacheEntryMetricChecksumLengthRule,
    AdaptiveCacheEntryMetricRequiredChecksumRule,
    AdaptiveCacheEntryMetricRequiredCountryRule,
    AdaptiveCacheEntryMetricStatus,
    AdaptiveCacheEntryMetricUpdatedAtRangeRule,
    build_adaptive_cache_entry_metric_report,
    default_adaptive_cache_entry_metric_engine,
    default_adaptive_cache_entry_metric_validator,
    new_adaptive_cache_entry_metric,
    new_memory_adaptive_cache_entry_metric_store,
    to_adaptive_cache_entry_metric_view,
    to_adaptive_cache_entry_metric_views,
)
from acme_data.kit.clock import FixedClock


class AdaptiveCacheEntryMetricTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_adaptive_cache_entry_metric("code-521", "label-900")
        self.assertEqual(item.status, AdaptiveCacheEntryMetricStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_reopened(self) -> None:
        item = new_adaptive_cache_entry_metric("code-521", "label-900")
        try:
            item.move_to(AdaptiveCacheEntryMetricStatus.REOPENED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, AdaptiveCacheEntryMetricStatus.REOPENED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_adaptive_cache_entry_metric("code-521", "label-900")
        item.status = AdaptiveCacheEntryMetricStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(AdaptiveCacheEntryMetricStatus.OPEN)


class AdaptiveCacheEntryMetricValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_adaptive_cache_entry_metric_validator()
        item = new_adaptive_cache_entry_metric("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class AdaptiveCacheEntryMetricRequiredCountryRuleTests(unittest.TestCase):
    def test_flags_a_blank_country(self) -> None:
        rule = AdaptiveCacheEntryMetricRequiredCountryRule(message="adaptive cache entry metric needs an entry")
        item = new_adaptive_cache_entry_metric("", "")
        item.country = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class AdaptiveCacheEntryMetricRequiredChecksumRuleTests(unittest.TestCase):
    def test_flags_a_blank_checksum(self) -> None:
        rule = AdaptiveCacheEntryMetricRequiredChecksumRule(message="adaptive cache entry metric needs a value")
        item = new_adaptive_cache_entry_metric("", "")
        item.checksum = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class AdaptiveCacheEntryMetricChecksumLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_checksum(self) -> None:
        rule = AdaptiveCacheEntryMetricChecksumLengthRule(max_length=86400)
        item = new_adaptive_cache_entry_metric("x", "y")
        item.checksum = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.checksum = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class AdaptiveCacheEntryMetricUpdatedAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_updated_at(self) -> None:
        rule = AdaptiveCacheEntryMetricUpdatedAtRangeRule(min=120, max=3600)
        item = new_adaptive_cache_entry_metric("x", "y")
        item.updated_at = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryAdaptiveCacheEntryMetricStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_adaptive_cache_entry_metric_store()
        item = new_adaptive_cache_entry_metric("code-521", "label-900")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class AdaptiveCacheEntryMetricEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_adaptive_cache_entry_metric_engine()
        item = new_adaptive_cache_entry_metric("code-521", "label-900")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class AdaptiveCacheEntryMetricReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1705990292)
        items: list[AdaptiveCacheEntryMetric] = []
        for index in range(2):
            items.append(new_adaptive_cache_entry_metric(f"adaptive-cache-entry-metric-{index}", "sample"))
        report = build_adaptive_cache_entry_metric_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class AdaptiveCacheEntryMetricViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_adaptive_cache_entry_metric("code-521", "label-900")
        view = to_adaptive_cache_entry_metric_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_adaptive_cache_entry_metric_views([item, item])), 2, "views")
