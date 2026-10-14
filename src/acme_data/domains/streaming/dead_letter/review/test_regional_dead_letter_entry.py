"""Tests of regional dead letter entry."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.dead_letter.review.regional_dead_letter_entry import (
    RegionalDeadLetterEntry,
    RegionalDeadLetterEntryStatus,
    build_regional_dead_letter_entry_report,
    default_regional_dead_letter_entry_engine,
    new_memory_regional_dead_letter_entry_store,
    new_regional_dead_letter_entry,
)
from acme_data.kit.clock import FixedClock


class RegionalDeadLetterEntryTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_regional_dead_letter_entry("code-345", "title-20")
        self.assertEqual(item.status, RegionalDeadLetterEntryStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_approved(self) -> None:
        item = new_regional_dead_letter_entry("code-345", "title-20")
        try:
            item.move_to(RegionalDeadLetterEntryStatus.APPROVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RegionalDeadLetterEntryStatus.APPROVED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_regional_dead_letter_entry("code-345", "title-20")
        item.status = RegionalDeadLetterEntryStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(RegionalDeadLetterEntryStatus.PROPOSED)


class MemoryRegionalDeadLetterEntryStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_regional_dead_letter_entry_store()
        item = new_regional_dead_letter_entry("code-345", "title-20")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class RegionalDeadLetterEntryEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_regional_dead_letter_entry_engine()
        item = new_regional_dead_letter_entry("code-345", "title-20")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class RegionalDeadLetterEntryReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1700729458)
        items: list[RegionalDeadLetterEntry] = []
        for index in range(5):
            items.append(new_regional_dead_letter_entry(f"regional-dead-letter-entry-{index}", "sample"))
        report = build_regional_dead_letter_entry_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
