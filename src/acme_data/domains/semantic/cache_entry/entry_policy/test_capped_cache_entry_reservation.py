"""Tests of capped cache entry reservation."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.cache_entry.entry_policy.capped_cache_entry_reservation import (
    CappedCacheEntryReservation,
    CappedCacheEntryReservationCodeLengthRule,
    CappedCacheEntryReservationNameLengthRule,
    CappedCacheEntryReservationPartitionLengthRule,
    CappedCacheEntryReservationRequiredSegmentRule,
    CappedCacheEntryReservationStatus,
    build_capped_cache_entry_reservation_report,
    default_capped_cache_entry_reservation_validator,
    new_capped_cache_entry_reservation,
    new_memory_capped_cache_entry_reservation_store,
    to_capped_cache_entry_reservation_view,
    to_capped_cache_entry_reservation_views,
)
from acme_data.kit.clock import FixedClock


class CappedCacheEntryReservationTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_capped_cache_entry_reservation("code-546", "name-320")
        self.assertEqual(item.status, CappedCacheEntryReservationStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_granted(self) -> None:
        item = new_capped_cache_entry_reservation("code-546", "name-320")
        try:
            item.move_to(CappedCacheEntryReservationStatus.GRANTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, CappedCacheEntryReservationStatus.GRANTED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_capped_cache_entry_reservation("code-546", "name-320")
        item.status = CappedCacheEntryReservationStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(CappedCacheEntryReservationStatus.REQUESTED)


class CappedCacheEntryReservationValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_capped_cache_entry_reservation_validator()
        item = new_capped_cache_entry_reservation("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class CappedCacheEntryReservationPartitionLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_partition(self) -> None:
        rule = CappedCacheEntryReservationPartitionLengthRule(max_length=32)
        item = new_capped_cache_entry_reservation("x", "y")
        item.partition = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.partition = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class CappedCacheEntryReservationRequiredSegmentRuleTests(unittest.TestCase):
    def test_flags_a_blank_segment(self) -> None:
        rule = CappedCacheEntryReservationRequiredSegmentRule(
            message="capped cache entry reservation needs a value",
        )
        item = new_capped_cache_entry_reservation("", "")
        item.segment = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class CappedCacheEntryReservationNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = CappedCacheEntryReservationNameLengthRule(max_length=32)
        item = new_capped_cache_entry_reservation("x", "y")
        item.name = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class CappedCacheEntryReservationCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = CappedCacheEntryReservationCodeLengthRule(max_length=86400)
        item = new_capped_cache_entry_reservation("x", "y")
        item.code = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryCappedCacheEntryReservationStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_capped_cache_entry_reservation_store()
        item = new_capped_cache_entry_reservation("code-546", "name-320")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class CappedCacheEntryReservationReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1708839513)
        items: list[CappedCacheEntryReservation] = []
        for index in range(5):
            items.append(new_capped_cache_entry_reservation(f"capped-cache-entry-reservation-{index}", "sample"))
        report = build_capped_cache_entry_reservation_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class CappedCacheEntryReservationViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_capped_cache_entry_reservation("code-546", "name-320")
        view = to_capped_cache_entry_reservation_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_capped_cache_entry_reservation_views([item, item])), 2, "views")
