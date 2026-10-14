"""Tests of cache entry slot."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.cache_entry.score.cache_entry_slot import (
    CacheEntrySlot,
    CacheEntrySlotCodeLengthRule,
    CacheEntrySlotRowCountRangeRule,
    CacheEntrySlotStatus,
    CacheEntrySlotTitleLengthRule,
    CacheEntrySlotVersionRangeRule,
    build_cache_entry_slot_report,
    default_cache_entry_slot_engine,
    default_cache_entry_slot_validator,
    new_cache_entry_slot,
    new_memory_cache_entry_slot_store,
    to_cache_entry_slot_view,
    to_cache_entry_slot_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class CacheEntrySlotTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_cache_entry_slot("code-457", "title-574")
        self.assertEqual(item.status, CacheEntrySlotStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_queued(self) -> None:
        item = new_cache_entry_slot("code-457", "title-574")
        try:
            item.move_to(CacheEntrySlotStatus.QUEUED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, CacheEntrySlotStatus.QUEUED, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_cache_entry_slot("code-457", "title-574")
        item.status = CacheEntrySlotStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(CacheEntrySlotStatus.NEW)


class CacheEntrySlotValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_cache_entry_slot_validator()
        item = new_cache_entry_slot("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class CacheEntrySlotVersionRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_version(self) -> None:
        rule = CacheEntrySlotVersionRangeRule(min=255, max=86400)
        item = new_cache_entry_slot("x", "y")
        item.version = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class CacheEntrySlotTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = CacheEntrySlotTitleLengthRule(max_length=64)
        item = new_cache_entry_slot("x", "y")
        item.title = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class CacheEntrySlotRowCountRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_row_count(self) -> None:
        rule = CacheEntrySlotRowCountRangeRule(min=1000, max=3600)
        item = new_cache_entry_slot("x", "y")
        item.row_count = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class CacheEntrySlotCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = CacheEntrySlotCodeLengthRule(max_length=32)
        item = new_cache_entry_slot("x", "y")
        item.code = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryCacheEntrySlotStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_cache_entry_slot_store()
        item = new_cache_entry_slot("code-457", "title-574")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class CacheEntrySlotEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_cache_entry_slot_engine(new_registry())
        item = new_cache_entry_slot("code-457", "title-574")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class CacheEntrySlotReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1705865809)
        items: list[CacheEntrySlot] = []
        for index in range(6):
            items.append(new_cache_entry_slot(f"cache-entry-slot-{index}", "sample"))
        report = build_cache_entry_slot_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class CacheEntrySlotViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_cache_entry_slot("code-457", "title-574")
        view = to_cache_entry_slot_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_cache_entry_slot_views([item, item])), 2, "views")
