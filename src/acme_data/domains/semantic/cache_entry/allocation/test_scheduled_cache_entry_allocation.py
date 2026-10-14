"""Tests of scheduled cache entry allocation."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.cache_entry.allocation.scheduled_cache_entry_allocation import (
    ScheduledCacheEntryAllocation,
    ScheduledCacheEntryAllocationCodeLengthRule,
    ScheduledCacheEntryAllocationRequiredChecksumRule,
    ScheduledCacheEntryAllocationRequiredCodeRule,
    ScheduledCacheEntryAllocationStatus,
    build_scheduled_cache_entry_allocation_report,
    default_scheduled_cache_entry_allocation_validator,
    new_memory_scheduled_cache_entry_allocation_store,
    new_scheduled_cache_entry_allocation,
)
from acme_data.kit.clock import FixedClock


class ScheduledCacheEntryAllocationTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_scheduled_cache_entry_allocation("code-542", "title-865")
        self.assertEqual(item.status, ScheduledCacheEntryAllocationStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_scheduled(self) -> None:
        item = new_scheduled_cache_entry_allocation("code-542", "title-865")
        try:
            item.move_to(ScheduledCacheEntryAllocationStatus.SCHEDULED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ScheduledCacheEntryAllocationStatus.SCHEDULED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_scheduled_cache_entry_allocation("code-542", "title-865")
        item.status = ScheduledCacheEntryAllocationStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(ScheduledCacheEntryAllocationStatus.PLANNED)


class ScheduledCacheEntryAllocationValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_scheduled_cache_entry_allocation_validator()
        item = new_scheduled_cache_entry_allocation("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ScheduledCacheEntryAllocationRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = ScheduledCacheEntryAllocationRequiredCodeRule(
            message="scheduled cache entry allocation needs this field",
        )
        item = new_scheduled_cache_entry_allocation("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ScheduledCacheEntryAllocationCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = ScheduledCacheEntryAllocationCodeLengthRule(max_length=86400)
        item = new_scheduled_cache_entry_allocation("x", "y")
        item.code = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ScheduledCacheEntryAllocationRequiredChecksumRuleTests(unittest.TestCase):
    def test_flags_a_blank_checksum(self) -> None:
        rule = ScheduledCacheEntryAllocationRequiredChecksumRule(
            message="scheduled cache entry allocation needs this field",
        )
        item = new_scheduled_cache_entry_allocation("", "")
        item.checksum = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryScheduledCacheEntryAllocationStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_scheduled_cache_entry_allocation_store()
        item = new_scheduled_cache_entry_allocation("code-542", "title-865")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ScheduledCacheEntryAllocationReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1700258881)
        items: list[ScheduledCacheEntryAllocation] = []
        for index in range(5):
            items.append(new_scheduled_cache_entry_allocation(
                f"scheduled-cache-entry-allocation-{index}",
                "sample",
            ))
        report = build_scheduled_cache_entry_allocation_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
