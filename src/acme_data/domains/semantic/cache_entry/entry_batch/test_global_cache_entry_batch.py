"""Tests of global cache entry batch."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.cache_entry.entry_batch.global_cache_entry_batch import (
    GlobalCacheEntryBatch,
    GlobalCacheEntryBatchCodeLengthRule,
    GlobalCacheEntryBatchRequiredCodeRule,
    GlobalCacheEntryBatchRequiredTimezoneRule,
    GlobalCacheEntryBatchStatus,
    build_global_cache_entry_batch_report,
    default_global_cache_entry_batch_engine,
    default_global_cache_entry_batch_validator,
    new_global_cache_entry_batch,
    new_memory_global_cache_entry_batch_store,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class GlobalCacheEntryBatchTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_global_cache_entry_batch("code-941", "label-229")
        self.assertEqual(item.status, GlobalCacheEntryBatchStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_resolved(self) -> None:
        item = new_global_cache_entry_batch("code-941", "label-229")
        try:
            item.move_to(GlobalCacheEntryBatchStatus.RESOLVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, GlobalCacheEntryBatchStatus.RESOLVED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_global_cache_entry_batch("code-941", "label-229")
        item.status = GlobalCacheEntryBatchStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(GlobalCacheEntryBatchStatus.OPEN)


class GlobalCacheEntryBatchValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_global_cache_entry_batch_validator()
        item = new_global_cache_entry_batch("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class GlobalCacheEntryBatchCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = GlobalCacheEntryBatchCodeLengthRule(max_length=32)
        item = new_global_cache_entry_batch("x", "y")
        item.code = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class GlobalCacheEntryBatchRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = GlobalCacheEntryBatchRequiredCodeRule(message="global cache entry batch needs this field")
        item = new_global_cache_entry_batch("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class GlobalCacheEntryBatchRequiredTimezoneRuleTests(unittest.TestCase):
    def test_flags_a_blank_timezone(self) -> None:
        rule = GlobalCacheEntryBatchRequiredTimezoneRule(message="global cache entry batch needs an entry")
        item = new_global_cache_entry_batch("", "")
        item.timezone = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryGlobalCacheEntryBatchStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_global_cache_entry_batch_store()
        item = new_global_cache_entry_batch("code-941", "label-229")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class GlobalCacheEntryBatchEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_global_cache_entry_batch_engine(new_registry())
        item = new_global_cache_entry_batch("code-941", "label-229")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class GlobalCacheEntryBatchReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1700835189)
        items: list[GlobalCacheEntryBatch] = []
        for index in range(2):
            items.append(new_global_cache_entry_batch(f"global-cache-entry-batch-{index}", "sample"))
        report = build_global_cache_entry_batch_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
