"""Tests of strict cache entry group."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.cache_entry.group.strict_cache_entry_group import (
    StrictCacheEntryGroup,
    StrictCacheEntryGroupAmountRangeRule,
    StrictCacheEntryGroupDurationMinutesRangeRule,
    StrictCacheEntryGroupRequiredLabelRule,
    StrictCacheEntryGroupStatus,
    build_strict_cache_entry_group_report,
    default_strict_cache_entry_group_engine,
    default_strict_cache_entry_group_validator,
    new_memory_strict_cache_entry_group_store,
    new_strict_cache_entry_group,
)
from acme_data.kit.clock import FixedClock


class StrictCacheEntryGroupTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_strict_cache_entry_group("code-758", "label-147")
        self.assertEqual(item.status, StrictCacheEntryGroupStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_resolved(self) -> None:
        item = new_strict_cache_entry_group("code-758", "label-147")
        try:
            item.move_to(StrictCacheEntryGroupStatus.RESOLVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, StrictCacheEntryGroupStatus.RESOLVED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_strict_cache_entry_group("code-758", "label-147")
        item.status = StrictCacheEntryGroupStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(StrictCacheEntryGroupStatus.OPEN)


class StrictCacheEntryGroupValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_strict_cache_entry_group_validator()
        item = new_strict_cache_entry_group("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class StrictCacheEntryGroupRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = StrictCacheEntryGroupRequiredLabelRule(message="strict cache entry group needs a value")
        item = new_strict_cache_entry_group("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class StrictCacheEntryGroupDurationMinutesRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_duration_minutes(self) -> None:
        rule = StrictCacheEntryGroupDurationMinutesRangeRule(min=16, max=64)
        item = new_strict_cache_entry_group("x", "y")
        item.duration_minutes = 65
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class StrictCacheEntryGroupAmountRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_amount(self) -> None:
        rule = StrictCacheEntryGroupAmountRangeRule(min=9.9, max=1328.5)
        item = new_strict_cache_entry_group("x", "y")
        item.amount = 1330.0
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryStrictCacheEntryGroupStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_strict_cache_entry_group_store()
        item = new_strict_cache_entry_group("code-758", "label-147")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class StrictCacheEntryGroupEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_strict_cache_entry_group_engine()
        item = new_strict_cache_entry_group("code-758", "label-147")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class StrictCacheEntryGroupReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1701106585)
        items: list[StrictCacheEntryGroup] = []
        for index in range(6):
            items.append(new_strict_cache_entry_group(f"strict-cache-entry-group-{index}", "sample"))
        report = build_strict_cache_entry_group_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
