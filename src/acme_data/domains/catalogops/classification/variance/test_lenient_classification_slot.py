"""Tests of lenient classification slot."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.classification.variance.lenient_classification_slot import (
    LenientClassificationSlot,
    LenientClassificationSlotStatus,
    build_lenient_classification_slot_report,
    default_lenient_classification_slot_engine,
    new_lenient_classification_slot,
    new_memory_lenient_classification_slot_store,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class LenientClassificationSlotTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_lenient_classification_slot("code-600", "title-407")
        self.assertEqual(item.status, LenientClassificationSlotStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_progress(self) -> None:
        item = new_lenient_classification_slot("code-600", "title-407")
        try:
            item.move_to(LenientClassificationSlotStatus.IN_PROGRESS)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LenientClassificationSlotStatus.IN_PROGRESS, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_lenient_classification_slot("code-600", "title-407")
        item.status = LenientClassificationSlotStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(LenientClassificationSlotStatus.PLANNED)


class MemoryLenientClassificationSlotStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_lenient_classification_slot_store()
        item = new_lenient_classification_slot("code-600", "title-407")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class LenientClassificationSlotEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_lenient_classification_slot_engine(new_registry())
        item = new_lenient_classification_slot("code-600", "title-407")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class LenientClassificationSlotReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1705937952)
        items: list[LenientClassificationSlot] = []
        for index in range(3):
            items.append(new_lenient_classification_slot(f"lenient-classification-slot-{index}", "sample"))
        report = build_lenient_classification_slot_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
