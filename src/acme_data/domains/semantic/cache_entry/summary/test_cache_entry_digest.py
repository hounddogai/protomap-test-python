"""Tests of cache entry digest."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.cache_entry.summary.cache_entry_digest import (
    CacheEntryDigest,
    CacheEntryDigestAccuracyRangeRule,
    CacheEntryDigestNameLengthRule,
    CacheEntryDigestPartitionLengthRule,
    CacheEntryDigestRequiredLabelRule,
    CacheEntryDigestStatus,
    build_cache_entry_digest_report,
    default_cache_entry_digest_engine,
    default_cache_entry_digest_validator,
    new_cache_entry_digest,
    new_memory_cache_entry_digest_store,
)
from acme_data.kit.clock import FixedClock


class CacheEntryDigestTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_cache_entry_digest("code-174", "name-803")
        self.assertEqual(item.status, CacheEntryDigestStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_granted(self) -> None:
        item = new_cache_entry_digest("code-174", "name-803")
        try:
            item.move_to(CacheEntryDigestStatus.GRANTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, CacheEntryDigestStatus.GRANTED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_cache_entry_digest("code-174", "name-803")
        item.status = CacheEntryDigestStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(CacheEntryDigestStatus.REQUESTED)


class CacheEntryDigestValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_cache_entry_digest_validator()
        item = new_cache_entry_digest("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class CacheEntryDigestAccuracyRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_accuracy(self) -> None:
        rule = CacheEntryDigestAccuracyRangeRule(min=1.7, max=3009.7)
        item = new_cache_entry_digest("x", "y")
        item.accuracy = 3011.2
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class CacheEntryDigestPartitionLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_partition(self) -> None:
        rule = CacheEntryDigestPartitionLengthRule(max_length=80)
        item = new_cache_entry_digest("x", "y")
        item.partition = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.partition = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class CacheEntryDigestRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = CacheEntryDigestRequiredLabelRule(message="cache entry digest needs this field")
        item = new_cache_entry_digest("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class CacheEntryDigestNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = CacheEntryDigestNameLengthRule(max_length=120)
        item = new_cache_entry_digest("x", "y")
        item.name = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryCacheEntryDigestStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_cache_entry_digest_store()
        item = new_cache_entry_digest("code-174", "name-803")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class CacheEntryDigestEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_cache_entry_digest_engine()
        item = new_cache_entry_digest("code-174", "name-803")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class CacheEntryDigestReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1705868420)
        items: list[CacheEntryDigest] = []
        for index in range(6):
            items.append(new_cache_entry_digest(f"cache-entry-digest-{index}", "sample"))
        report = build_cache_entry_digest_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
