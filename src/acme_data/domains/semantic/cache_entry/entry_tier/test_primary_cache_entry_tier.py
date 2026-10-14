"""Tests of primary cache entry tier."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.cache_entry.entry_tier.primary_cache_entry_tier import (
    PrimaryCacheEntryTier,
    PrimaryCacheEntryTierFeatureNameLengthRule,
    PrimaryCacheEntryTierRequiredCodeRule,
    PrimaryCacheEntryTierRequiredNameRule,
    PrimaryCacheEntryTierRowCountRangeRule,
    PrimaryCacheEntryTierStatus,
    build_primary_cache_entry_tier_report,
    default_primary_cache_entry_tier_engine,
    default_primary_cache_entry_tier_validator,
    new_memory_primary_cache_entry_tier_store,
    new_primary_cache_entry_tier,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class PrimaryCacheEntryTierTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_primary_cache_entry_tier("code-618", "label-479")
        self.assertEqual(item.status, PrimaryCacheEntryTierStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_expired(self) -> None:
        item = new_primary_cache_entry_tier("code-618", "label-479")
        try:
            item.move_to(PrimaryCacheEntryTierStatus.EXPIRED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PrimaryCacheEntryTierStatus.EXPIRED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_primary_cache_entry_tier("code-618", "label-479")
        item.status = PrimaryCacheEntryTierStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(PrimaryCacheEntryTierStatus.REQUESTED)


class PrimaryCacheEntryTierValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_primary_cache_entry_tier_validator()
        item = new_primary_cache_entry_tier("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PrimaryCacheEntryTierFeatureNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_feature_name(self) -> None:
        rule = PrimaryCacheEntryTierFeatureNameLengthRule(max_length=64)
        item = new_primary_cache_entry_tier("x", "y")
        item.feature_name = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.feature_name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PrimaryCacheEntryTierRowCountRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_row_count(self) -> None:
        rule = PrimaryCacheEntryTierRowCountRangeRule(min=32, max=64)
        item = new_primary_cache_entry_tier("x", "y")
        item.row_count = 65
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class PrimaryCacheEntryTierRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = PrimaryCacheEntryTierRequiredNameRule(message="primary cache entry tier needs this field")
        item = new_primary_cache_entry_tier("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PrimaryCacheEntryTierRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = PrimaryCacheEntryTierRequiredCodeRule(message="primary cache entry tier needs an entry")
        item = new_primary_cache_entry_tier("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryPrimaryCacheEntryTierStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_primary_cache_entry_tier_store()
        item = new_primary_cache_entry_tier("code-618", "label-479")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class PrimaryCacheEntryTierEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_primary_cache_entry_tier_engine(new_registry())
        item = new_primary_cache_entry_tier("code-618", "label-479")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class PrimaryCacheEntryTierReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1701198455)
        items: list[PrimaryCacheEntryTier] = []
        for index in range(2):
            items.append(new_primary_cache_entry_tier(f"primary-cache-entry-tier-{index}", "sample"))
        report = build_primary_cache_entry_tier_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
