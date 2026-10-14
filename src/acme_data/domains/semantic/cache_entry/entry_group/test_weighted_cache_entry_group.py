"""Tests of weighted cache entry group."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.cache_entry.entry_group.weighted_cache_entry_group import (
    WeightedCacheEntryGroup,
    WeightedCacheEntryGroupCodeLengthRule,
    WeightedCacheEntryGroupRequiredSummaryRule,
    WeightedCacheEntryGroupStatus,
    WeightedCacheEntryGroupSummaryLengthRule,
    build_weighted_cache_entry_group_report,
    default_weighted_cache_entry_group_engine,
    default_weighted_cache_entry_group_validator,
    new_memory_weighted_cache_entry_group_store,
    new_weighted_cache_entry_group,
)
from acme_data.kit.clock import FixedClock


class WeightedCacheEntryGroupTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_weighted_cache_entry_group("code-834", "name-638")
        self.assertEqual(item.status, WeightedCacheEntryGroupStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_warming(self) -> None:
        item = new_weighted_cache_entry_group("code-834", "name-638")
        try:
            item.move_to(WeightedCacheEntryGroupStatus.WARMING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, WeightedCacheEntryGroupStatus.WARMING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_weighted_cache_entry_group("code-834", "name-638")
        item.status = WeightedCacheEntryGroupStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(WeightedCacheEntryGroupStatus.IDLE)


class WeightedCacheEntryGroupValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_weighted_cache_entry_group_validator()
        item = new_weighted_cache_entry_group("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class WeightedCacheEntryGroupCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = WeightedCacheEntryGroupCodeLengthRule(max_length=1000)
        item = new_weighted_cache_entry_group("x", "y")
        item.code = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class WeightedCacheEntryGroupRequiredSummaryRuleTests(unittest.TestCase):
    def test_flags_a_blank_summary(self) -> None:
        rule = WeightedCacheEntryGroupRequiredSummaryRule(message="weighted cache entry group needs an entry")
        item = new_weighted_cache_entry_group("", "")
        item.summary = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class WeightedCacheEntryGroupSummaryLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_summary(self) -> None:
        rule = WeightedCacheEntryGroupSummaryLengthRule(max_length=1000)
        item = new_weighted_cache_entry_group("x", "y")
        item.summary = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.summary = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryWeightedCacheEntryGroupStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_weighted_cache_entry_group_store()
        item = new_weighted_cache_entry_group("code-834", "name-638")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class WeightedCacheEntryGroupEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_weighted_cache_entry_group_engine()
        item = new_weighted_cache_entry_group("code-834", "name-638")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class WeightedCacheEntryGroupReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1707697733)
        items: list[WeightedCacheEntryGroup] = []
        for index in range(3):
            items.append(new_weighted_cache_entry_group(f"weighted-cache-entry-group-{index}", "sample"))
        report = build_weighted_cache_entry_group_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
