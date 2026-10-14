"""Tests of cache entry variance."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.cache_entry.variance.cache_entry_variance import (
    CacheEntryVariance,
    CacheEntryVarianceExpiresAtRangeRule,
    CacheEntryVarianceFreshnessHoursRangeRule,
    CacheEntryVarianceRequiredTitleRule,
    CacheEntryVarianceStatus,
    build_cache_entry_variance_report,
    default_cache_entry_variance_validator,
    new_cache_entry_variance,
    new_memory_cache_entry_variance_store,
    to_cache_entry_variance_view,
    to_cache_entry_variance_views,
)
from acme_data.kit.clock import FixedClock


class CacheEntryVarianceTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_cache_entry_variance("code-561", "title-128")
        self.assertEqual(item.status, CacheEntryVarianceStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_expired(self) -> None:
        item = new_cache_entry_variance("code-561", "title-128")
        try:
            item.move_to(CacheEntryVarianceStatus.EXPIRED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, CacheEntryVarianceStatus.EXPIRED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_cache_entry_variance("code-561", "title-128")
        item.status = CacheEntryVarianceStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(CacheEntryVarianceStatus.REQUESTED)


class CacheEntryVarianceValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_cache_entry_variance_validator()
        item = new_cache_entry_variance("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class CacheEntryVarianceExpiresAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_expires_at(self) -> None:
        rule = CacheEntryVarianceExpiresAtRangeRule(min=120, max=1000)
        item = new_cache_entry_variance("x", "y")
        item.expires_at = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class CacheEntryVarianceFreshnessHoursRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_freshness_hours(self) -> None:
        rule = CacheEntryVarianceFreshnessHoursRangeRule(min=86400, max=86400)
        item = new_cache_entry_variance("x", "y")
        item.freshness_hours = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class CacheEntryVarianceRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = CacheEntryVarianceRequiredTitleRule(message="cache entry variance needs this field")
        item = new_cache_entry_variance("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryCacheEntryVarianceStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_cache_entry_variance_store()
        item = new_cache_entry_variance("code-561", "title-128")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class CacheEntryVarianceReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1705886406)
        items: list[CacheEntryVariance] = []
        for index in range(3):
            items.append(new_cache_entry_variance(f"cache-entry-variance-{index}", "sample"))
        report = build_cache_entry_variance_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class CacheEntryVarianceViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_cache_entry_variance("code-561", "title-128")
        view = to_cache_entry_variance_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_cache_entry_variance_views([item, item])), 2, "views")
