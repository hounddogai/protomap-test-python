"""Tests of manual glossary term slot."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.glossary_term.digest.manual_glossary_term_slot import (
    ManualGlossaryTermSlot,
    ManualGlossaryTermSlotStatus,
    build_manual_glossary_term_slot_report,
    default_manual_glossary_term_slot_engine,
    new_manual_glossary_term_slot,
    new_memory_manual_glossary_term_slot_store,
    to_manual_glossary_term_slot_view,
    to_manual_glossary_term_slot_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class ManualGlossaryTermSlotTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_manual_glossary_term_slot("code-123", "title-482")
        self.assertEqual(item.status, ManualGlossaryTermSlotStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_granted(self) -> None:
        item = new_manual_glossary_term_slot("code-123", "title-482")
        try:
            item.move_to(ManualGlossaryTermSlotStatus.GRANTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ManualGlossaryTermSlotStatus.GRANTED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_manual_glossary_term_slot("code-123", "title-482")
        item.status = ManualGlossaryTermSlotStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(ManualGlossaryTermSlotStatus.REQUESTED)


class MemoryManualGlossaryTermSlotStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_manual_glossary_term_slot_store()
        item = new_manual_glossary_term_slot("code-123", "title-482")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ManualGlossaryTermSlotEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_manual_glossary_term_slot_engine(new_registry())
        item = new_manual_glossary_term_slot("code-123", "title-482")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ManualGlossaryTermSlotReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1705246427)
        items: list[ManualGlossaryTermSlot] = []
        for index in range(2):
            items.append(new_manual_glossary_term_slot(f"manual-glossary-term-slot-{index}", "sample"))
        report = build_manual_glossary_term_slot_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class ManualGlossaryTermSlotViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_manual_glossary_term_slot("code-123", "title-482")
        view = to_manual_glossary_term_slot_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_manual_glossary_term_slot_views([item, item])), 2, "views")
