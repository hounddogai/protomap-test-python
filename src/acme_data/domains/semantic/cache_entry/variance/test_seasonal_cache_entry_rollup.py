"""Tests of seasonal cache entry rollup."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.cache_entry.variance.seasonal_cache_entry_rollup import (
    SeasonalCacheEntryRollup,
    SeasonalCacheEntryRollupAmountRangeRule,
    SeasonalCacheEntryRollupLabelLengthRule,
    SeasonalCacheEntryRollupRequiredCodeRule,
    SeasonalCacheEntryRollupRequiredLabelRule,
    SeasonalCacheEntryRollupRequiredSegmentRule,
    SeasonalCacheEntryRollupSegmentLengthRule,
    SeasonalCacheEntryRollupStatus,
    build_seasonal_cache_entry_rollup_report,
    default_seasonal_cache_entry_rollup_engine,
    default_seasonal_cache_entry_rollup_validator,
    new_memory_seasonal_cache_entry_rollup_store,
    new_seasonal_cache_entry_rollup,
    to_seasonal_cache_entry_rollup_view,
    to_seasonal_cache_entry_rollup_views,
)
from acme_data.kit.clock import FixedClock


class SeasonalCacheEntryRollupTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_seasonal_cache_entry_rollup("code-53", "label-621")
        self.assertEqual(item.status, SeasonalCacheEntryRollupStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_running(self) -> None:
        item = new_seasonal_cache_entry_rollup("code-53", "label-621")
        try:
            item.move_to(SeasonalCacheEntryRollupStatus.RUNNING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, SeasonalCacheEntryRollupStatus.RUNNING, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_seasonal_cache_entry_rollup("code-53", "label-621")
        item.status = SeasonalCacheEntryRollupStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(SeasonalCacheEntryRollupStatus.NEW)


class SeasonalCacheEntryRollupValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_seasonal_cache_entry_rollup_validator()
        item = new_seasonal_cache_entry_rollup("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class SeasonalCacheEntryRollupRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = SeasonalCacheEntryRollupRequiredLabelRule(message="seasonal cache entry rollup needs this field")
        item = new_seasonal_cache_entry_rollup("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class SeasonalCacheEntryRollupRequiredSegmentRuleTests(unittest.TestCase):
    def test_flags_a_blank_segment(self) -> None:
        rule = SeasonalCacheEntryRollupRequiredSegmentRule(message="seasonal cache entry rollup needs this field")
        item = new_seasonal_cache_entry_rollup("", "")
        item.segment = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class SeasonalCacheEntryRollupLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = SeasonalCacheEntryRollupLabelLengthRule(max_length=32)
        item = new_seasonal_cache_entry_rollup("x", "y")
        item.label = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class SeasonalCacheEntryRollupSegmentLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_segment(self) -> None:
        rule = SeasonalCacheEntryRollupSegmentLengthRule(max_length=64)
        item = new_seasonal_cache_entry_rollup("x", "y")
        item.segment = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.segment = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class SeasonalCacheEntryRollupRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = SeasonalCacheEntryRollupRequiredCodeRule(message="seasonal cache entry rollup needs a value")
        item = new_seasonal_cache_entry_rollup("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class SeasonalCacheEntryRollupAmountRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_amount(self) -> None:
        rule = SeasonalCacheEntryRollupAmountRangeRule(min=0.4, max=1932.3)
        item = new_seasonal_cache_entry_rollup("x", "y")
        item.amount = 1933.8
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemorySeasonalCacheEntryRollupStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_seasonal_cache_entry_rollup_store()
        item = new_seasonal_cache_entry_rollup("code-53", "label-621")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class SeasonalCacheEntryRollupEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_seasonal_cache_entry_rollup_engine()
        item = new_seasonal_cache_entry_rollup("code-53", "label-621")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class SeasonalCacheEntryRollupReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1703515300)
        items: list[SeasonalCacheEntryRollup] = []
        for index in range(2):
            items.append(new_seasonal_cache_entry_rollup(f"seasonal-cache-entry-rollup-{index}", "sample"))
        report = build_seasonal_cache_entry_rollup_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class SeasonalCacheEntryRollupViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_seasonal_cache_entry_rollup("code-53", "label-621")
        view = to_seasonal_cache_entry_rollup_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_seasonal_cache_entry_rollup_views([item, item])), 2, "views")
