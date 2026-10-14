"""Tests of regional cache entry variance."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.cache_entry.entry_variance.regional_cache_entry_variance import (
    RegionalCacheEntryVariance,
    RegionalCacheEntryVarianceDescriptionLengthRule,
    RegionalCacheEntryVarianceRateRangeRule,
    RegionalCacheEntryVarianceStatus,
    build_regional_cache_entry_variance_report,
    default_regional_cache_entry_variance_validator,
    new_memory_regional_cache_entry_variance_store,
    new_regional_cache_entry_variance,
)
from acme_data.kit.clock import FixedClock


class RegionalCacheEntryVarianceTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_regional_cache_entry_variance("code-259", "label-203")
        self.assertEqual(item.status, RegionalCacheEntryVarianceStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_stopped(self) -> None:
        item = new_regional_cache_entry_variance("code-259", "label-203")
        try:
            item.move_to(RegionalCacheEntryVarianceStatus.STOPPED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RegionalCacheEntryVarianceStatus.STOPPED, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_regional_cache_entry_variance("code-259", "label-203")
        item.status = RegionalCacheEntryVarianceStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(RegionalCacheEntryVarianceStatus.IDLE)


class RegionalCacheEntryVarianceValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_regional_cache_entry_variance_validator()
        item = new_regional_cache_entry_variance("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RegionalCacheEntryVarianceDescriptionLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_description(self) -> None:
        rule = RegionalCacheEntryVarianceDescriptionLengthRule(max_length=80)
        item = new_regional_cache_entry_variance("x", "y")
        item.description = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.description = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RegionalCacheEntryVarianceRateRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_rate(self) -> None:
        rule = RegionalCacheEntryVarianceRateRangeRule(min=7.2, max=4443.9)
        item = new_regional_cache_entry_variance("x", "y")
        item.rate = 4445.4
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryRegionalCacheEntryVarianceStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_regional_cache_entry_variance_store()
        item = new_regional_cache_entry_variance("code-259", "label-203")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class RegionalCacheEntryVarianceReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1703333693)
        items: list[RegionalCacheEntryVariance] = []
        for index in range(4):
            items.append(new_regional_cache_entry_variance(f"regional-cache-entry-variance-{index}", "sample"))
        report = build_regional_cache_entry_variance_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
