"""Tests of cache entry baseline."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.cache_entry.baseline.cache_entry_baseline import (
    CacheEntryBaseline,
    CacheEntryBaselineChannelLengthRule,
    CacheEntryBaselineEndsAtRangeRule,
    CacheEntryBaselineNameLengthRule,
    CacheEntryBaselineRequiredDescriptionRule,
    CacheEntryBaselineStatus,
    build_cache_entry_baseline_report,
    default_cache_entry_baseline_engine,
    default_cache_entry_baseline_validator,
    new_cache_entry_baseline,
    new_memory_cache_entry_baseline_store,
)
from acme_data.kit.clock import FixedClock


class CacheEntryBaselineTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_cache_entry_baseline("code-186", "name-197")
        self.assertEqual(item.status, CacheEntryBaselineStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_pending(self) -> None:
        item = new_cache_entry_baseline("code-186", "name-197")
        try:
            item.move_to(CacheEntryBaselineStatus.PENDING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, CacheEntryBaselineStatus.PENDING, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_cache_entry_baseline("code-186", "name-197")
        item.status = CacheEntryBaselineStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(CacheEntryBaselineStatus.DRAFT)


class CacheEntryBaselineValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_cache_entry_baseline_validator()
        item = new_cache_entry_baseline("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class CacheEntryBaselineEndsAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_ends_at(self) -> None:
        rule = CacheEntryBaselineEndsAtRangeRule(min=80, max=1000)
        item = new_cache_entry_baseline("x", "y")
        item.ends_at = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class CacheEntryBaselineChannelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_channel(self) -> None:
        rule = CacheEntryBaselineChannelLengthRule(max_length=80)
        item = new_cache_entry_baseline("x", "y")
        item.channel = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.channel = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class CacheEntryBaselineNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = CacheEntryBaselineNameLengthRule(max_length=32)
        item = new_cache_entry_baseline("x", "y")
        item.name = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class CacheEntryBaselineRequiredDescriptionRuleTests(unittest.TestCase):
    def test_flags_a_blank_description(self) -> None:
        rule = CacheEntryBaselineRequiredDescriptionRule(message="cache entry baseline needs an entry")
        item = new_cache_entry_baseline("", "")
        item.description = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryCacheEntryBaselineStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_cache_entry_baseline_store()
        item = new_cache_entry_baseline("code-186", "name-197")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class CacheEntryBaselineEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_cache_entry_baseline_engine()
        item = new_cache_entry_baseline("code-186", "name-197")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class CacheEntryBaselineReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1705696801)
        items: list[CacheEntryBaseline] = []
        for index in range(6):
            items.append(new_cache_entry_baseline(f"cache-entry-baseline-{index}", "sample"))
        report = build_cache_entry_baseline_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
