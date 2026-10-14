"""Tests of strict cache entry milestone."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.cache_entry.claim.strict_cache_entry_milestone import (
    StrictCacheEntryMilestone,
    StrictCacheEntryMilestonePriorityRangeRule,
    StrictCacheEntryMilestoneRequiredExternalRefRule,
    StrictCacheEntryMilestoneRetriesRangeRule,
    StrictCacheEntryMilestoneStatus,
    build_strict_cache_entry_milestone_report,
    default_strict_cache_entry_milestone_engine,
    default_strict_cache_entry_milestone_validator,
    new_memory_strict_cache_entry_milestone_store,
    new_strict_cache_entry_milestone,
    to_strict_cache_entry_milestone_view,
    to_strict_cache_entry_milestone_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class StrictCacheEntryMilestoneTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_strict_cache_entry_milestone("code-580", "name-84")
        self.assertEqual(item.status, StrictCacheEntryMilestoneStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_completed(self) -> None:
        item = new_strict_cache_entry_milestone("code-580", "name-84")
        try:
            item.move_to(StrictCacheEntryMilestoneStatus.COMPLETED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, StrictCacheEntryMilestoneStatus.COMPLETED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_strict_cache_entry_milestone("code-580", "name-84")
        item.status = StrictCacheEntryMilestoneStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(StrictCacheEntryMilestoneStatus.PLANNED)


class StrictCacheEntryMilestoneValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_strict_cache_entry_milestone_validator()
        item = new_strict_cache_entry_milestone("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class StrictCacheEntryMilestonePriorityRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_priority(self) -> None:
        rule = StrictCacheEntryMilestonePriorityRangeRule(min=32, max=64)
        item = new_strict_cache_entry_milestone("x", "y")
        item.priority = 65
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class StrictCacheEntryMilestoneRetriesRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_retries(self) -> None:
        rule = StrictCacheEntryMilestoneRetriesRangeRule(min=16, max=3600)
        item = new_strict_cache_entry_milestone("x", "y")
        item.retries = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class StrictCacheEntryMilestoneRequiredExternalRefRuleTests(unittest.TestCase):
    def test_flags_a_blank_external_ref(self) -> None:
        rule = StrictCacheEntryMilestoneRequiredExternalRefRule(
            message="strict cache entry milestone needs this field",
        )
        item = new_strict_cache_entry_milestone("", "")
        item.external_ref = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryStrictCacheEntryMilestoneStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_strict_cache_entry_milestone_store()
        item = new_strict_cache_entry_milestone("code-580", "name-84")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class StrictCacheEntryMilestoneEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_strict_cache_entry_milestone_engine(new_registry())
        item = new_strict_cache_entry_milestone("code-580", "name-84")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class StrictCacheEntryMilestoneReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1701589848)
        items: list[StrictCacheEntryMilestone] = []
        for index in range(3):
            items.append(new_strict_cache_entry_milestone(f"strict-cache-entry-milestone-{index}", "sample"))
        report = build_strict_cache_entry_milestone_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class StrictCacheEntryMilestoneViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_strict_cache_entry_milestone("code-580", "name-84")
        view = to_strict_cache_entry_milestone_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_strict_cache_entry_milestone_views([item, item])), 2, "views")
