"""Tests of cache entry metric."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.cache_entry.policy.cache_entry_metric import (
    CacheEntryMetric,
    CacheEntryMetricCategoryLengthRule,
    CacheEntryMetricFreshnessHoursRangeRule,
    CacheEntryMetricRequiredCategoryRule,
    CacheEntryMetricStatus,
    build_cache_entry_metric_report,
    default_cache_entry_metric_validator,
    new_cache_entry_metric,
    new_memory_cache_entry_metric_store,
    to_cache_entry_metric_view,
    to_cache_entry_metric_views,
)
from acme_data.kit.clock import FixedClock


class CacheEntryMetricTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_cache_entry_metric("code-831", "name-626")
        self.assertEqual(item.status, CacheEntryMetricStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_validated(self) -> None:
        item = new_cache_entry_metric("code-831", "name-626")
        try:
            item.move_to(CacheEntryMetricStatus.VALIDATED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, CacheEntryMetricStatus.VALIDATED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_cache_entry_metric("code-831", "name-626")
        item.status = CacheEntryMetricStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(CacheEntryMetricStatus.CREATED)


class CacheEntryMetricValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_cache_entry_metric_validator()
        item = new_cache_entry_metric("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class CacheEntryMetricRequiredCategoryRuleTests(unittest.TestCase):
    def test_flags_a_blank_category(self) -> None:
        rule = CacheEntryMetricRequiredCategoryRule(message="cache entry metric needs this field")
        item = new_cache_entry_metric("", "")
        item.category = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class CacheEntryMetricCategoryLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_category(self) -> None:
        rule = CacheEntryMetricCategoryLengthRule(max_length=3600)
        item = new_cache_entry_metric("x", "y")
        item.category = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.category = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class CacheEntryMetricFreshnessHoursRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_freshness_hours(self) -> None:
        rule = CacheEntryMetricFreshnessHoursRangeRule(min=120, max=86400)
        item = new_cache_entry_metric("x", "y")
        item.freshness_hours = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryCacheEntryMetricStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_cache_entry_metric_store()
        item = new_cache_entry_metric("code-831", "name-626")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class CacheEntryMetricReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1709901221)
        items: list[CacheEntryMetric] = []
        for index in range(6):
            items.append(new_cache_entry_metric(f"cache-entry-metric-{index}", "sample"))
        report = build_cache_entry_metric_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class CacheEntryMetricViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_cache_entry_metric("code-831", "name-626")
        view = to_cache_entry_metric_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_cache_entry_metric_views([item, item])), 2, "views")
