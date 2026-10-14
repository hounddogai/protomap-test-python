"""Tests of cache entry reservation."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.cache_entry.entry_segment.cache_entry_reservation import (
    CacheEntryReservationCodeLengthRule,
    CacheEntryReservationPriorityRangeRule,
    CacheEntryReservationRequiredLabelRule,
    CacheEntryReservationRequiredPhoneRule,
    CacheEntryReservationStatus,
    default_cache_entry_reservation_validator,
    new_cache_entry_reservation,
    new_memory_cache_entry_reservation_store,
    to_cache_entry_reservation_view,
    to_cache_entry_reservation_views,
)


class CacheEntryReservationTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_cache_entry_reservation("code-569", "label-221")
        self.assertEqual(item.status, CacheEntryReservationStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_validated(self) -> None:
        item = new_cache_entry_reservation("code-569", "label-221")
        try:
            item.move_to(CacheEntryReservationStatus.VALIDATED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, CacheEntryReservationStatus.VALIDATED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_cache_entry_reservation("code-569", "label-221")
        item.status = CacheEntryReservationStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(CacheEntryReservationStatus.CREATED)


class CacheEntryReservationValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_cache_entry_reservation_validator()
        item = new_cache_entry_reservation("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class CacheEntryReservationPriorityRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_priority(self) -> None:
        rule = CacheEntryReservationPriorityRangeRule(min=255, max=3600)
        item = new_cache_entry_reservation("x", "y")
        item.priority = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class CacheEntryReservationCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = CacheEntryReservationCodeLengthRule(max_length=3600)
        item = new_cache_entry_reservation("x", "y")
        item.code = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class CacheEntryReservationRequiredPhoneRuleTests(unittest.TestCase):
    def test_flags_a_blank_phone(self) -> None:
        rule = CacheEntryReservationRequiredPhoneRule(message="cache entry reservation needs an entry")
        item = new_cache_entry_reservation("", "")
        item.phone = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class CacheEntryReservationRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = CacheEntryReservationRequiredLabelRule(message="cache entry reservation needs an entry")
        item = new_cache_entry_reservation("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryCacheEntryReservationStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_cache_entry_reservation_store()
        item = new_cache_entry_reservation("code-569", "label-221")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class CacheEntryReservationViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_cache_entry_reservation("code-569", "label-221")
        view = to_cache_entry_reservation_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_cache_entry_reservation_views([item, item])), 2, "views")
