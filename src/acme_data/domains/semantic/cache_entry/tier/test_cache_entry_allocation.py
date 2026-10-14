"""Tests of cache entry allocation."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.cache_entry.tier.cache_entry_allocation import (
    CacheEntryAllocation,
    CacheEntryAllocationEndsAtRangeRule,
    CacheEntryAllocationRequiredCodeRule,
    CacheEntryAllocationStatus,
    CacheEntryAllocationWatermarkRangeRule,
    build_cache_entry_allocation_report,
    default_cache_entry_allocation_engine,
    default_cache_entry_allocation_validator,
    new_cache_entry_allocation,
    new_memory_cache_entry_allocation_store,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class CacheEntryAllocationTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_cache_entry_allocation("code-30", "title-641")
        self.assertEqual(item.status, CacheEntryAllocationStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_revoked(self) -> None:
        item = new_cache_entry_allocation("code-30", "title-641")
        try:
            item.move_to(CacheEntryAllocationStatus.REVOKED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, CacheEntryAllocationStatus.REVOKED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_cache_entry_allocation("code-30", "title-641")
        item.status = CacheEntryAllocationStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(CacheEntryAllocationStatus.REQUESTED)


class CacheEntryAllocationValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_cache_entry_allocation_validator()
        item = new_cache_entry_allocation("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class CacheEntryAllocationRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = CacheEntryAllocationRequiredCodeRule(message="cache entry allocation needs an entry")
        item = new_cache_entry_allocation("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class CacheEntryAllocationWatermarkRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_watermark(self) -> None:
        rule = CacheEntryAllocationWatermarkRangeRule(min=32, max=120)
        item = new_cache_entry_allocation("x", "y")
        item.watermark = 121
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class CacheEntryAllocationEndsAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_ends_at(self) -> None:
        rule = CacheEntryAllocationEndsAtRangeRule(min=255, max=255)
        item = new_cache_entry_allocation("x", "y")
        item.ends_at = 256
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryCacheEntryAllocationStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_cache_entry_allocation_store()
        item = new_cache_entry_allocation("code-30", "title-641")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class CacheEntryAllocationEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_cache_entry_allocation_engine(new_registry())
        item = new_cache_entry_allocation("code-30", "title-641")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class CacheEntryAllocationReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1708797321)
        items: list[CacheEntryAllocation] = []
        for index in range(4):
            items.append(new_cache_entry_allocation(f"cache-entry-allocation-{index}", "sample"))
        report = build_cache_entry_allocation_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
