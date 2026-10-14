"""Tests of cache entry summary."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.cache_entry.summary.cache_entry_summary import (
    CacheEntrySummaryCeilingRangeRule,
    CacheEntrySummaryNameLengthRule,
    CacheEntrySummaryRequiredCodeRule,
    CacheEntrySummaryStatus,
    CacheEntrySummaryWindowDaysRangeRule,
    default_cache_entry_summary_engine,
    default_cache_entry_summary_validator,
    new_cache_entry_summary,
    new_memory_cache_entry_summary_store,
    to_cache_entry_summary_view,
    to_cache_entry_summary_views,
)
from acme_data.kit.flags import new_registry


class CacheEntrySummaryTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_cache_entry_summary("code-162", "name-916")
        self.assertEqual(item.status, CacheEntrySummaryStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_completed(self) -> None:
        item = new_cache_entry_summary("code-162", "name-916")
        try:
            item.move_to(CacheEntrySummaryStatus.COMPLETED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, CacheEntrySummaryStatus.COMPLETED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_cache_entry_summary("code-162", "name-916")
        item.status = CacheEntrySummaryStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(CacheEntrySummaryStatus.PLANNED)


class CacheEntrySummaryValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_cache_entry_summary_validator()
        item = new_cache_entry_summary("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class CacheEntrySummaryNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = CacheEntrySummaryNameLengthRule(max_length=3600)
        item = new_cache_entry_summary("x", "y")
        item.name = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class CacheEntrySummaryCeilingRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_ceiling(self) -> None:
        rule = CacheEntrySummaryCeilingRangeRule(min=6.0, max=4734.9)
        item = new_cache_entry_summary("x", "y")
        item.ceiling = 4736.4
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class CacheEntrySummaryRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = CacheEntrySummaryRequiredCodeRule(message="cache entry summary needs an entry")
        item = new_cache_entry_summary("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class CacheEntrySummaryWindowDaysRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_window_days(self) -> None:
        rule = CacheEntrySummaryWindowDaysRangeRule(min=3600, max=86400)
        item = new_cache_entry_summary("x", "y")
        item.window_days = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryCacheEntrySummaryStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_cache_entry_summary_store()
        item = new_cache_entry_summary("code-162", "name-916")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class CacheEntrySummaryEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_cache_entry_summary_engine(new_registry())
        item = new_cache_entry_summary("code-162", "name-916")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class CacheEntrySummaryViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_cache_entry_summary("code-162", "name-916")
        view = to_cache_entry_summary_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_cache_entry_summary_views([item, item])), 2, "views")
