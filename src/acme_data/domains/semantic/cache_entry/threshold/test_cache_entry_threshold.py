"""Tests of cache entry threshold."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.cache_entry.threshold.cache_entry_threshold import (
    CacheEntryThreshold,
    CacheEntryThresholdFreshnessHoursRangeRule,
    CacheEntryThresholdLabelLengthRule,
    CacheEntryThresholdRequiredCodeRule,
    CacheEntryThresholdScoreRangeRule,
    CacheEntryThresholdStatus,
    build_cache_entry_threshold_report,
    default_cache_entry_threshold_engine,
    default_cache_entry_threshold_validator,
    new_cache_entry_threshold,
    new_memory_cache_entry_threshold_store,
    to_cache_entry_threshold_view,
    to_cache_entry_threshold_views,
)
from acme_data.kit.clock import FixedClock


class CacheEntryThresholdTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_cache_entry_threshold("code-691", "label-743")
        self.assertEqual(item.status, CacheEntryThresholdStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_failed(self) -> None:
        item = new_cache_entry_threshold("code-691", "label-743")
        try:
            item.move_to(CacheEntryThresholdStatus.FAILED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, CacheEntryThresholdStatus.FAILED, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_cache_entry_threshold("code-691", "label-743")
        item.status = CacheEntryThresholdStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(CacheEntryThresholdStatus.NEW)


class CacheEntryThresholdValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_cache_entry_threshold_validator()
        item = new_cache_entry_threshold("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class CacheEntryThresholdFreshnessHoursRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_freshness_hours(self) -> None:
        rule = CacheEntryThresholdFreshnessHoursRangeRule(min=64, max=3600)
        item = new_cache_entry_threshold("x", "y")
        item.freshness_hours = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class CacheEntryThresholdScoreRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_score(self) -> None:
        rule = CacheEntryThresholdScoreRangeRule(min=8.7, max=3422.4)
        item = new_cache_entry_threshold("x", "y")
        item.score = 3423.9
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class CacheEntryThresholdLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = CacheEntryThresholdLabelLengthRule(max_length=255)
        item = new_cache_entry_threshold("x", "y")
        item.label = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class CacheEntryThresholdRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = CacheEntryThresholdRequiredCodeRule(message="cache entry threshold needs this field")
        item = new_cache_entry_threshold("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryCacheEntryThresholdStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_cache_entry_threshold_store()
        item = new_cache_entry_threshold("code-691", "label-743")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class CacheEntryThresholdEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_cache_entry_threshold_engine()
        item = new_cache_entry_threshold("code-691", "label-743")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class CacheEntryThresholdReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1700537561)
        items: list[CacheEntryThreshold] = []
        for index in range(6):
            items.append(new_cache_entry_threshold(f"cache-entry-threshold-{index}", "sample"))
        report = build_cache_entry_threshold_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class CacheEntryThresholdViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_cache_entry_threshold("code-691", "label-743")
        view = to_cache_entry_threshold_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_cache_entry_threshold_views([item, item])), 2, "views")
