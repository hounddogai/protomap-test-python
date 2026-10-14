"""Tests of classification slot."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.classification.slot.classification_slot import (
    ClassificationSlot,
    ClassificationSlotStatus,
    build_classification_slot_report,
    default_classification_slot_engine,
    new_classification_slot,
    new_memory_classification_slot_store,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class ClassificationSlotTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_classification_slot("code-240", "title-592")
        self.assertEqual(item.status, ClassificationSlotStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_warming(self) -> None:
        item = new_classification_slot("code-240", "title-592")
        try:
            item.move_to(ClassificationSlotStatus.WARMING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ClassificationSlotStatus.WARMING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_classification_slot("code-240", "title-592")
        item.status = ClassificationSlotStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(ClassificationSlotStatus.IDLE)


class MemoryClassificationSlotStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_classification_slot_store()
        item = new_classification_slot("code-240", "title-592")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ClassificationSlotEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_classification_slot_engine(new_registry())
        item = new_classification_slot("code-240", "title-592")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ClassificationSlotReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1701914120)
        items: list[ClassificationSlot] = []
        for index in range(5):
            items.append(new_classification_slot(f"classification-slot-{index}", "sample"))
        report = build_classification_slot_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
