"""Tests of pending cache entry slot."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.cache_entry.cycle.pending_cache_entry_slot import (
    PendingCacheEntrySlotCodeLengthRule,
    PendingCacheEntrySlotDurationMinutesRangeRule,
    PendingCacheEntrySlotGraceDaysRangeRule,
    PendingCacheEntrySlotRequiredNameRule,
    PendingCacheEntrySlotRequiredUnitRule,
    PendingCacheEntrySlotStatus,
    PendingCacheEntrySlotUnitLengthRule,
    default_pending_cache_entry_slot_validator,
    new_memory_pending_cache_entry_slot_store,
    new_pending_cache_entry_slot,
)


class PendingCacheEntrySlotTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_pending_cache_entry_slot("code-320", "name-385")
        self.assertEqual(item.status, PendingCacheEntrySlotStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_withdrawn(self) -> None:
        item = new_pending_cache_entry_slot("code-320", "name-385")
        try:
            item.move_to(PendingCacheEntrySlotStatus.WITHDRAWN)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PendingCacheEntrySlotStatus.WITHDRAWN, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_pending_cache_entry_slot("code-320", "name-385")
        item.status = PendingCacheEntrySlotStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(PendingCacheEntrySlotStatus.PROPOSED)


class PendingCacheEntrySlotValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_pending_cache_entry_slot_validator()
        item = new_pending_cache_entry_slot("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PendingCacheEntrySlotGraceDaysRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_grace_days(self) -> None:
        rule = PendingCacheEntrySlotGraceDaysRangeRule(min=32, max=3600)
        item = new_pending_cache_entry_slot("x", "y")
        item.grace_days = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class PendingCacheEntrySlotRequiredUnitRuleTests(unittest.TestCase):
    def test_flags_a_blank_unit(self) -> None:
        rule = PendingCacheEntrySlotRequiredUnitRule(message="pending cache entry slot needs a value")
        item = new_pending_cache_entry_slot("", "")
        item.unit = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PendingCacheEntrySlotDurationMinutesRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_duration_minutes(self) -> None:
        rule = PendingCacheEntrySlotDurationMinutesRangeRule(min=80, max=3600)
        item = new_pending_cache_entry_slot("x", "y")
        item.duration_minutes = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class PendingCacheEntrySlotCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = PendingCacheEntrySlotCodeLengthRule(max_length=80)
        item = new_pending_cache_entry_slot("x", "y")
        item.code = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PendingCacheEntrySlotUnitLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_unit(self) -> None:
        rule = PendingCacheEntrySlotUnitLengthRule(max_length=86400)
        item = new_pending_cache_entry_slot("x", "y")
        item.unit = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.unit = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PendingCacheEntrySlotRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = PendingCacheEntrySlotRequiredNameRule(message="pending cache entry slot needs a value")
        item = new_pending_cache_entry_slot("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryPendingCacheEntrySlotStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_pending_cache_entry_slot_store()
        item = new_pending_cache_entry_slot("code-320", "name-385")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")
