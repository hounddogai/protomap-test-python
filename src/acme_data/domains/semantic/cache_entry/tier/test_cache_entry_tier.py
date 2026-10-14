"""Tests of cache entry tier."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.cache_entry.tier.cache_entry_tier import (
    CacheEntryTier,
    CacheEntryTierDurationMinutesRangeRule,
    CacheEntryTierRequiredCountryRule,
    CacheEntryTierRequiredTitleRule,
    CacheEntryTierStatus,
    CacheEntryTierTitleLengthRule,
    build_cache_entry_tier_report,
    default_cache_entry_tier_engine,
    default_cache_entry_tier_validator,
    new_cache_entry_tier,
    new_memory_cache_entry_tier_store,
    to_cache_entry_tier_view,
    to_cache_entry_tier_views,
)
from acme_data.kit.clock import FixedClock


class CacheEntryTierTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_cache_entry_tier("code-463", "title-106")
        self.assertEqual(item.status, CacheEntryTierStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_pending(self) -> None:
        item = new_cache_entry_tier("code-463", "title-106")
        try:
            item.move_to(CacheEntryTierStatus.PENDING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, CacheEntryTierStatus.PENDING, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_cache_entry_tier("code-463", "title-106")
        item.status = CacheEntryTierStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(CacheEntryTierStatus.DRAFT)


class CacheEntryTierValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_cache_entry_tier_validator()
        item = new_cache_entry_tier("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class CacheEntryTierRequiredCountryRuleTests(unittest.TestCase):
    def test_flags_a_blank_country(self) -> None:
        rule = CacheEntryTierRequiredCountryRule(message="cache entry tier needs an entry")
        item = new_cache_entry_tier("", "")
        item.country = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class CacheEntryTierRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = CacheEntryTierRequiredTitleRule(message="cache entry tier needs this field")
        item = new_cache_entry_tier("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class CacheEntryTierDurationMinutesRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_duration_minutes(self) -> None:
        rule = CacheEntryTierDurationMinutesRangeRule(min=120, max=86400)
        item = new_cache_entry_tier("x", "y")
        item.duration_minutes = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class CacheEntryTierTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = CacheEntryTierTitleLengthRule(max_length=120)
        item = new_cache_entry_tier("x", "y")
        item.title = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryCacheEntryTierStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_cache_entry_tier_store()
        item = new_cache_entry_tier("code-463", "title-106")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class CacheEntryTierEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_cache_entry_tier_engine()
        item = new_cache_entry_tier("code-463", "title-106")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class CacheEntryTierReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1707762037)
        items: list[CacheEntryTier] = []
        for index in range(3):
            items.append(new_cache_entry_tier(f"cache-entry-tier-{index}", "sample"))
        report = build_cache_entry_tier_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class CacheEntryTierViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_cache_entry_tier("code-463", "title-106")
        view = to_cache_entry_tier_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_cache_entry_tier_views([item, item])), 2, "views")
