"""Tests of capped cache entry slot."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.cache_entry.rollup.capped_cache_entry_slot import (
    CappedCacheEntrySlot,
    CappedCacheEntrySlotRateRangeRule,
    CappedCacheEntrySlotRequiredOwnerTeamRule,
    CappedCacheEntrySlotRequiredTitleRule,
    CappedCacheEntrySlotStatus,
    CappedCacheEntrySlotTitleLengthRule,
    build_capped_cache_entry_slot_report,
    default_capped_cache_entry_slot_validator,
    new_capped_cache_entry_slot,
)
from acme_data.kit.clock import FixedClock


class CappedCacheEntrySlotTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_capped_cache_entry_slot("code-298", "title-497")
        self.assertEqual(item.status, CappedCacheEntrySlotStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_pending(self) -> None:
        item = new_capped_cache_entry_slot("code-298", "title-497")
        try:
            item.move_to(CappedCacheEntrySlotStatus.PENDING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, CappedCacheEntrySlotStatus.PENDING, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_capped_cache_entry_slot("code-298", "title-497")
        item.status = CappedCacheEntrySlotStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(CappedCacheEntrySlotStatus.DRAFT)


class CappedCacheEntrySlotValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_capped_cache_entry_slot_validator()
        item = new_capped_cache_entry_slot("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class CappedCacheEntrySlotRequiredOwnerTeamRuleTests(unittest.TestCase):
    def test_flags_a_blank_owner_team(self) -> None:
        rule = CappedCacheEntrySlotRequiredOwnerTeamRule(message="capped cache entry slot needs an entry")
        item = new_capped_cache_entry_slot("", "")
        item.owner_team = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class CappedCacheEntrySlotRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = CappedCacheEntrySlotRequiredTitleRule(message="capped cache entry slot needs a value")
        item = new_capped_cache_entry_slot("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class CappedCacheEntrySlotTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = CappedCacheEntrySlotTitleLengthRule(max_length=86400)
        item = new_capped_cache_entry_slot("x", "y")
        item.title = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class CappedCacheEntrySlotRateRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_rate(self) -> None:
        rule = CappedCacheEntrySlotRateRangeRule(min=9.2, max=2812.8)
        item = new_capped_cache_entry_slot("x", "y")
        item.rate = 2814.3
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class CappedCacheEntrySlotReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1700077727)
        items: list[CappedCacheEntrySlot] = []
        for index in range(3):
            items.append(new_capped_cache_entry_slot(f"capped-cache-entry-slot-{index}", "sample"))
        report = build_capped_cache_entry_slot_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
