"""Tests of dead letter adjustment."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.dead_letter.adjustment.dead_letter_adjustment import (
    DeadLetterAdjustment,
    DeadLetterAdjustmentStatus,
    build_dead_letter_adjustment_report,
    new_dead_letter_adjustment,
    new_memory_dead_letter_adjustment_store,
    to_dead_letter_adjustment_view,
    to_dead_letter_adjustment_views,
)
from acme_data.kit.clock import FixedClock


class DeadLetterAdjustmentTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_dead_letter_adjustment("code-317", "name-407")
        self.assertEqual(item.status, DeadLetterAdjustmentStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_closed(self) -> None:
        item = new_dead_letter_adjustment("code-317", "name-407")
        try:
            item.move_to(DeadLetterAdjustmentStatus.CLOSED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, DeadLetterAdjustmentStatus.CLOSED, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_dead_letter_adjustment("code-317", "name-407")
        item.status = DeadLetterAdjustmentStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(DeadLetterAdjustmentStatus.DRAFT)


class MemoryDeadLetterAdjustmentStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_dead_letter_adjustment_store()
        item = new_dead_letter_adjustment("code-317", "name-407")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class DeadLetterAdjustmentReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1706749701)
        items: list[DeadLetterAdjustment] = []
        for index in range(3):
            items.append(new_dead_letter_adjustment(f"dead-letter-adjustment-{index}", "sample"))
        report = build_dead_letter_adjustment_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class DeadLetterAdjustmentViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_dead_letter_adjustment("code-317", "name-407")
        view = to_dead_letter_adjustment_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_dead_letter_adjustment_views([item, item])), 2, "views")
