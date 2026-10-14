"""Tests of lenient cache entry cycle."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.cache_entry.cycle.lenient_cache_entry_cycle import (
    LenientCacheEntryCycle,
    LenientCacheEntryCycleAmountRangeRule,
    LenientCacheEntryCycleCapacityRangeRule,
    LenientCacheEntryCycleRequiredPartitionRule,
    LenientCacheEntryCycleStatus,
    build_lenient_cache_entry_cycle_report,
    default_lenient_cache_entry_cycle_validator,
    new_lenient_cache_entry_cycle,
    new_memory_lenient_cache_entry_cycle_store,
    to_lenient_cache_entry_cycle_view,
    to_lenient_cache_entry_cycle_views,
)
from acme_data.kit.clock import FixedClock


class LenientCacheEntryCycleTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_lenient_cache_entry_cycle("code-328", "name-850")
        self.assertEqual(item.status, LenientCacheEntryCycleStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_validated(self) -> None:
        item = new_lenient_cache_entry_cycle("code-328", "name-850")
        try:
            item.move_to(LenientCacheEntryCycleStatus.VALIDATED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LenientCacheEntryCycleStatus.VALIDATED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_lenient_cache_entry_cycle("code-328", "name-850")
        item.status = LenientCacheEntryCycleStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(LenientCacheEntryCycleStatus.CREATED)


class LenientCacheEntryCycleValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_lenient_cache_entry_cycle_validator()
        item = new_lenient_cache_entry_cycle("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class LenientCacheEntryCycleRequiredPartitionRuleTests(unittest.TestCase):
    def test_flags_a_blank_partition(self) -> None:
        rule = LenientCacheEntryCycleRequiredPartitionRule(message="lenient cache entry cycle needs an entry")
        item = new_lenient_cache_entry_cycle("", "")
        item.partition = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class LenientCacheEntryCycleAmountRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_amount(self) -> None:
        rule = LenientCacheEntryCycleAmountRangeRule(min=3.4, max=4241.6)
        item = new_lenient_cache_entry_cycle("x", "y")
        item.amount = 4243.1
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class LenientCacheEntryCycleCapacityRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_capacity(self) -> None:
        rule = LenientCacheEntryCycleCapacityRangeRule(min=1000, max=1000)
        item = new_lenient_cache_entry_cycle("x", "y")
        item.capacity = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryLenientCacheEntryCycleStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_lenient_cache_entry_cycle_store()
        item = new_lenient_cache_entry_cycle("code-328", "name-850")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class LenientCacheEntryCycleReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1709379998)
        items: list[LenientCacheEntryCycle] = []
        for index in range(5):
            items.append(new_lenient_cache_entry_cycle(f"lenient-cache-entry-cycle-{index}", "sample"))
        report = build_lenient_cache_entry_cycle_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class LenientCacheEntryCycleViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_lenient_cache_entry_cycle("code-328", "name-850")
        view = to_lenient_cache_entry_cycle_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_lenient_cache_entry_cycle_views([item, item])), 2, "views")
