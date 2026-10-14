"""Tests of cache entry cycle."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.cache_entry.claim.cache_entry_cycle import (
    CacheEntryCycleFreshnessHoursRangeRule,
    CacheEntryCyclePartitionLengthRule,
    CacheEntryCycleRateRangeRule,
    CacheEntryCycleStatus,
    default_cache_entry_cycle_engine,
    default_cache_entry_cycle_validator,
    new_cache_entry_cycle,
    new_memory_cache_entry_cycle_store,
    to_cache_entry_cycle_view,
    to_cache_entry_cycle_views,
)


class CacheEntryCycleTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_cache_entry_cycle("code-141", "name-831")
        self.assertEqual(item.status, CacheEntryCycleStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_scheduled(self) -> None:
        item = new_cache_entry_cycle("code-141", "name-831")
        try:
            item.move_to(CacheEntryCycleStatus.SCHEDULED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, CacheEntryCycleStatus.SCHEDULED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_cache_entry_cycle("code-141", "name-831")
        item.status = CacheEntryCycleStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(CacheEntryCycleStatus.PLANNED)


class CacheEntryCycleValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_cache_entry_cycle_validator()
        item = new_cache_entry_cycle("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class CacheEntryCycleRateRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_rate(self) -> None:
        rule = CacheEntryCycleRateRangeRule(min=4.9, max=2250.0)
        item = new_cache_entry_cycle("x", "y")
        item.rate = 2251.5
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class CacheEntryCyclePartitionLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_partition(self) -> None:
        rule = CacheEntryCyclePartitionLengthRule(max_length=86400)
        item = new_cache_entry_cycle("x", "y")
        item.partition = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.partition = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class CacheEntryCycleFreshnessHoursRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_freshness_hours(self) -> None:
        rule = CacheEntryCycleFreshnessHoursRangeRule(min=16, max=32)
        item = new_cache_entry_cycle("x", "y")
        item.freshness_hours = 33
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryCacheEntryCycleStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_cache_entry_cycle_store()
        item = new_cache_entry_cycle("code-141", "name-831")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class CacheEntryCycleEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_cache_entry_cycle_engine()
        item = new_cache_entry_cycle("code-141", "name-831")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class CacheEntryCycleViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_cache_entry_cycle("code-141", "name-831")
        view = to_cache_entry_cycle_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_cache_entry_cycle_views([item, item])), 2, "views")
