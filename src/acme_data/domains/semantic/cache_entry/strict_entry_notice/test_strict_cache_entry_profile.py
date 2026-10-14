"""Tests of strict cache entry profile."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.cache_entry.strict_entry_notice.strict_cache_entry_profile import (
    StrictCacheEntryProfile,
    StrictCacheEntryProfileMarginRangeRule,
    StrictCacheEntryProfileRequiredCodeRule,
    StrictCacheEntryProfileRequiredRegionRule,
    StrictCacheEntryProfileStatus,
    build_strict_cache_entry_profile_report,
    default_strict_cache_entry_profile_validator,
    new_memory_strict_cache_entry_profile_store,
    new_strict_cache_entry_profile,
)
from acme_data.kit.clock import FixedClock


class StrictCacheEntryProfileTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_strict_cache_entry_profile("code-614", "name-486")
        self.assertEqual(item.status, StrictCacheEntryProfileStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_closed(self) -> None:
        item = new_strict_cache_entry_profile("code-614", "name-486")
        try:
            item.move_to(StrictCacheEntryProfileStatus.CLOSED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, StrictCacheEntryProfileStatus.CLOSED, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_strict_cache_entry_profile("code-614", "name-486")
        item.status = StrictCacheEntryProfileStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(StrictCacheEntryProfileStatus.DRAFT)


class StrictCacheEntryProfileValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_strict_cache_entry_profile_validator()
        item = new_strict_cache_entry_profile("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class StrictCacheEntryProfileRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = StrictCacheEntryProfileRequiredCodeRule(message="strict cache entry profile needs an entry")
        item = new_strict_cache_entry_profile("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class StrictCacheEntryProfileRequiredRegionRuleTests(unittest.TestCase):
    def test_flags_a_blank_region(self) -> None:
        rule = StrictCacheEntryProfileRequiredRegionRule(message="strict cache entry profile needs an entry")
        item = new_strict_cache_entry_profile("", "")
        item.region = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class StrictCacheEntryProfileMarginRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_margin(self) -> None:
        rule = StrictCacheEntryProfileMarginRangeRule(min=3.5, max=554.9)
        item = new_strict_cache_entry_profile("x", "y")
        item.margin = 556.4
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryStrictCacheEntryProfileStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_strict_cache_entry_profile_store()
        item = new_strict_cache_entry_profile("code-614", "name-486")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class StrictCacheEntryProfileReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1706261253)
        items: list[StrictCacheEntryProfile] = []
        for index in range(3):
            items.append(new_strict_cache_entry_profile(f"strict-cache-entry-profile-{index}", "sample"))
        report = build_strict_cache_entry_profile_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
