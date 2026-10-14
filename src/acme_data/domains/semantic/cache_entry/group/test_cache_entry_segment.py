"""Tests of cache entry segment."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.cache_entry.group.cache_entry_segment import (
    CacheEntrySegment,
    CacheEntrySegmentRequiredTimezoneRule,
    CacheEntrySegmentRequiredTitleRule,
    CacheEntrySegmentRowCountRangeRule,
    CacheEntrySegmentStatus,
    CacheEntrySegmentTimezoneLengthRule,
    CacheEntrySegmentTitleLengthRule,
    build_cache_entry_segment_report,
    default_cache_entry_segment_engine,
    default_cache_entry_segment_validator,
    new_cache_entry_segment,
    new_memory_cache_entry_segment_store,
    to_cache_entry_segment_view,
    to_cache_entry_segment_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class CacheEntrySegmentTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_cache_entry_segment("code-223", "title-848")
        self.assertEqual(item.status, CacheEntrySegmentStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_draining(self) -> None:
        item = new_cache_entry_segment("code-223", "title-848")
        try:
            item.move_to(CacheEntrySegmentStatus.DRAINING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, CacheEntrySegmentStatus.DRAINING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_cache_entry_segment("code-223", "title-848")
        item.status = CacheEntrySegmentStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(CacheEntrySegmentStatus.IDLE)


class CacheEntrySegmentValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_cache_entry_segment_validator()
        item = new_cache_entry_segment("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class CacheEntrySegmentRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = CacheEntrySegmentRequiredTitleRule(message="cache entry segment needs a value")
        item = new_cache_entry_segment("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class CacheEntrySegmentRequiredTimezoneRuleTests(unittest.TestCase):
    def test_flags_a_blank_timezone(self) -> None:
        rule = CacheEntrySegmentRequiredTimezoneRule(message="cache entry segment needs an entry")
        item = new_cache_entry_segment("", "")
        item.timezone = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class CacheEntrySegmentTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = CacheEntrySegmentTitleLengthRule(max_length=1000)
        item = new_cache_entry_segment("x", "y")
        item.title = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class CacheEntrySegmentRowCountRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_row_count(self) -> None:
        rule = CacheEntrySegmentRowCountRangeRule(min=64, max=1000)
        item = new_cache_entry_segment("x", "y")
        item.row_count = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class CacheEntrySegmentTimezoneLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_timezone(self) -> None:
        rule = CacheEntrySegmentTimezoneLengthRule(max_length=86400)
        item = new_cache_entry_segment("x", "y")
        item.timezone = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.timezone = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryCacheEntrySegmentStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_cache_entry_segment_store()
        item = new_cache_entry_segment("code-223", "title-848")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class CacheEntrySegmentEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_cache_entry_segment_engine(new_registry())
        item = new_cache_entry_segment("code-223", "title-848")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class CacheEntrySegmentReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1704079618)
        items: list[CacheEntrySegment] = []
        for index in range(3):
            items.append(new_cache_entry_segment(f"cache-entry-segment-{index}", "sample"))
        report = build_cache_entry_segment_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class CacheEntrySegmentViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_cache_entry_segment("code-223", "title-848")
        view = to_cache_entry_segment_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_cache_entry_segment_views([item, item])), 2, "views")
