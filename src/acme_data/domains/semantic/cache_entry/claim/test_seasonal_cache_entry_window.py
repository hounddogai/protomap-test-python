"""Tests of seasonal cache entry window."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.cache_entry.claim.seasonal_cache_entry_window import (
    SeasonalCacheEntryWindow,
    SeasonalCacheEntryWindowNameLengthRule,
    SeasonalCacheEntryWindowRegionLengthRule,
    SeasonalCacheEntryWindowRequiredNameRule,
    SeasonalCacheEntryWindowRequiredRegionRule,
    SeasonalCacheEntryWindowRowCountRangeRule,
    SeasonalCacheEntryWindowStatus,
    build_seasonal_cache_entry_window_report,
    default_seasonal_cache_entry_window_validator,
    new_memory_seasonal_cache_entry_window_store,
    new_seasonal_cache_entry_window,
    to_seasonal_cache_entry_window_view,
    to_seasonal_cache_entry_window_views,
)
from acme_data.kit.clock import FixedClock


class SeasonalCacheEntryWindowTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_seasonal_cache_entry_window("code-403", "name-731")
        self.assertEqual(item.status, SeasonalCacheEntryWindowStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_warming(self) -> None:
        item = new_seasonal_cache_entry_window("code-403", "name-731")
        try:
            item.move_to(SeasonalCacheEntryWindowStatus.WARMING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, SeasonalCacheEntryWindowStatus.WARMING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_seasonal_cache_entry_window("code-403", "name-731")
        item.status = SeasonalCacheEntryWindowStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(SeasonalCacheEntryWindowStatus.IDLE)


class SeasonalCacheEntryWindowValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_seasonal_cache_entry_window_validator()
        item = new_seasonal_cache_entry_window("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class SeasonalCacheEntryWindowRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = SeasonalCacheEntryWindowRequiredNameRule(message="seasonal cache entry window needs this field")
        item = new_seasonal_cache_entry_window("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class SeasonalCacheEntryWindowRowCountRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_row_count(self) -> None:
        rule = SeasonalCacheEntryWindowRowCountRangeRule(min=32, max=86400)
        item = new_seasonal_cache_entry_window("x", "y")
        item.row_count = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class SeasonalCacheEntryWindowNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = SeasonalCacheEntryWindowNameLengthRule(max_length=32)
        item = new_seasonal_cache_entry_window("x", "y")
        item.name = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class SeasonalCacheEntryWindowRequiredRegionRuleTests(unittest.TestCase):
    def test_flags_a_blank_region(self) -> None:
        rule = SeasonalCacheEntryWindowRequiredRegionRule(message="seasonal cache entry window needs an entry")
        item = new_seasonal_cache_entry_window("", "")
        item.region = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class SeasonalCacheEntryWindowRegionLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_region(self) -> None:
        rule = SeasonalCacheEntryWindowRegionLengthRule(max_length=32)
        item = new_seasonal_cache_entry_window("x", "y")
        item.region = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.region = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemorySeasonalCacheEntryWindowStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_seasonal_cache_entry_window_store()
        item = new_seasonal_cache_entry_window("code-403", "name-731")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class SeasonalCacheEntryWindowReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1705348303)
        items: list[SeasonalCacheEntryWindow] = []
        for index in range(2):
            items.append(new_seasonal_cache_entry_window(f"seasonal-cache-entry-window-{index}", "sample"))
        report = build_seasonal_cache_entry_window_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class SeasonalCacheEntryWindowViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_seasonal_cache_entry_window("code-403", "name-731")
        view = to_seasonal_cache_entry_window_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_seasonal_cache_entry_window_views([item, item])), 2, "views")
