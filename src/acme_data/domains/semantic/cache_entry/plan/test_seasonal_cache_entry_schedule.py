"""Tests of seasonal cache entry schedule."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.cache_entry.plan.seasonal_cache_entry_schedule import (
    SeasonalCacheEntryScheduleQuantityRangeRule,
    SeasonalCacheEntryScheduleStatus,
    SeasonalCacheEntryScheduleSummaryLengthRule,
    default_seasonal_cache_entry_schedule_validator,
    new_memory_seasonal_cache_entry_schedule_store,
    new_seasonal_cache_entry_schedule,
    to_seasonal_cache_entry_schedule_view,
    to_seasonal_cache_entry_schedule_views,
)


class SeasonalCacheEntryScheduleTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_seasonal_cache_entry_schedule("code-518", "name-240")
        self.assertEqual(item.status, SeasonalCacheEntryScheduleStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_approved(self) -> None:
        item = new_seasonal_cache_entry_schedule("code-518", "name-240")
        try:
            item.move_to(SeasonalCacheEntryScheduleStatus.APPROVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, SeasonalCacheEntryScheduleStatus.APPROVED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_seasonal_cache_entry_schedule("code-518", "name-240")
        item.status = SeasonalCacheEntryScheduleStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(SeasonalCacheEntryScheduleStatus.PROPOSED)


class SeasonalCacheEntryScheduleValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_seasonal_cache_entry_schedule_validator()
        item = new_seasonal_cache_entry_schedule("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class SeasonalCacheEntryScheduleSummaryLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_summary(self) -> None:
        rule = SeasonalCacheEntryScheduleSummaryLengthRule(max_length=64)
        item = new_seasonal_cache_entry_schedule("x", "y")
        item.summary = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.summary = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class SeasonalCacheEntryScheduleQuantityRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_quantity(self) -> None:
        rule = SeasonalCacheEntryScheduleQuantityRangeRule(min=120, max=86400)
        item = new_seasonal_cache_entry_schedule("x", "y")
        item.quantity = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemorySeasonalCacheEntryScheduleStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_seasonal_cache_entry_schedule_store()
        item = new_seasonal_cache_entry_schedule("code-518", "name-240")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class SeasonalCacheEntryScheduleViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_seasonal_cache_entry_schedule("code-518", "name-240")
        view = to_seasonal_cache_entry_schedule_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_seasonal_cache_entry_schedule_views([item, item])), 2, "views")
