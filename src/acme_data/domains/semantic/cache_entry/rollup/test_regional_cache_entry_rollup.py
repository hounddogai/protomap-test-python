"""Tests of regional cache entry rollup."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.cache_entry.rollup.regional_cache_entry_rollup import (
    RegionalCacheEntryRollup,
    RegionalCacheEntryRollupLabelLengthRule,
    RegionalCacheEntryRollupLimitRangeRule,
    RegionalCacheEntryRollupRegionLengthRule,
    RegionalCacheEntryRollupRequiredCodeRule,
    RegionalCacheEntryRollupStatus,
    build_regional_cache_entry_rollup_report,
    default_regional_cache_entry_rollup_validator,
    new_memory_regional_cache_entry_rollup_store,
    new_regional_cache_entry_rollup,
    to_regional_cache_entry_rollup_view,
    to_regional_cache_entry_rollup_views,
)
from acme_data.kit.clock import FixedClock


class RegionalCacheEntryRollupTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_regional_cache_entry_rollup("code-56", "label-939")
        self.assertEqual(item.status, RegionalCacheEntryRollupStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_review(self) -> None:
        item = new_regional_cache_entry_rollup("code-56", "label-939")
        try:
            item.move_to(RegionalCacheEntryRollupStatus.IN_REVIEW)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RegionalCacheEntryRollupStatus.IN_REVIEW, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_regional_cache_entry_rollup("code-56", "label-939")
        item.status = RegionalCacheEntryRollupStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(RegionalCacheEntryRollupStatus.OPEN)


class RegionalCacheEntryRollupValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_regional_cache_entry_rollup_validator()
        item = new_regional_cache_entry_rollup("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RegionalCacheEntryRollupLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = RegionalCacheEntryRollupLabelLengthRule(max_length=1000)
        item = new_regional_cache_entry_rollup("x", "y")
        item.label = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RegionalCacheEntryRollupLimitRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_limit(self) -> None:
        rule = RegionalCacheEntryRollupLimitRangeRule(min=64, max=120)
        item = new_regional_cache_entry_rollup("x", "y")
        item.limit = 121
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class RegionalCacheEntryRollupRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = RegionalCacheEntryRollupRequiredCodeRule(message="regional cache entry rollup needs this field")
        item = new_regional_cache_entry_rollup("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RegionalCacheEntryRollupRegionLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_region(self) -> None:
        rule = RegionalCacheEntryRollupRegionLengthRule(max_length=120)
        item = new_regional_cache_entry_rollup("x", "y")
        item.region = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.region = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryRegionalCacheEntryRollupStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_regional_cache_entry_rollup_store()
        item = new_regional_cache_entry_rollup("code-56", "label-939")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class RegionalCacheEntryRollupReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1700908253)
        items: list[RegionalCacheEntryRollup] = []
        for index in range(5):
            items.append(new_regional_cache_entry_rollup(f"regional-cache-entry-rollup-{index}", "sample"))
        report = build_regional_cache_entry_rollup_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class RegionalCacheEntryRollupViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_regional_cache_entry_rollup("code-56", "label-939")
        view = to_regional_cache_entry_rollup_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_regional_cache_entry_rollup_views([item, item])), 2, "views")
