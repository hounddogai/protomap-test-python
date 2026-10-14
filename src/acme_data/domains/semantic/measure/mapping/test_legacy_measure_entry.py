"""Tests of legacy measure entry."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.measure.mapping.legacy_measure_entry import (
    LegacyMeasureEntryStatus,
    default_legacy_measure_entry_engine,
    new_legacy_measure_entry,
    new_memory_legacy_measure_entry_store,
    to_legacy_measure_entry_view,
    to_legacy_measure_entry_views,
)


class LegacyMeasureEntryTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_legacy_measure_entry("code-270", "title-833")
        self.assertEqual(item.status, LegacyMeasureEntryStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_scheduled(self) -> None:
        item = new_legacy_measure_entry("code-270", "title-833")
        try:
            item.move_to(LegacyMeasureEntryStatus.SCHEDULED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LegacyMeasureEntryStatus.SCHEDULED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_legacy_measure_entry("code-270", "title-833")
        item.status = LegacyMeasureEntryStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(LegacyMeasureEntryStatus.PLANNED)


class MemoryLegacyMeasureEntryStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_legacy_measure_entry_store()
        item = new_legacy_measure_entry("code-270", "title-833")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class LegacyMeasureEntryEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_legacy_measure_entry_engine()
        item = new_legacy_measure_entry("code-270", "title-833")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class LegacyMeasureEntryViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_legacy_measure_entry("code-270", "title-833")
        view = to_legacy_measure_entry_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_legacy_measure_entry_views([item, item])), 2, "views")
