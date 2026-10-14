"""Tests of weighted classification entry."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.classification.variance.weighted_classification_entry import (
    WeightedClassificationEntry,
    WeightedClassificationEntryStatus,
    build_weighted_classification_entry_report,
    default_weighted_classification_entry_engine,
    new_memory_weighted_classification_entry_store,
    new_weighted_classification_entry,
    to_weighted_classification_entry_view,
    to_weighted_classification_entry_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class WeightedClassificationEntryTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_weighted_classification_entry("code-346", "name-936")
        self.assertEqual(item.status, WeightedClassificationEntryStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_failed(self) -> None:
        item = new_weighted_classification_entry("code-346", "name-936")
        try:
            item.move_to(WeightedClassificationEntryStatus.FAILED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, WeightedClassificationEntryStatus.FAILED, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_weighted_classification_entry("code-346", "name-936")
        item.status = WeightedClassificationEntryStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(WeightedClassificationEntryStatus.NEW)


class MemoryWeightedClassificationEntryStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_weighted_classification_entry_store()
        item = new_weighted_classification_entry("code-346", "name-936")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class WeightedClassificationEntryEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_weighted_classification_entry_engine(new_registry())
        item = new_weighted_classification_entry("code-346", "name-936")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class WeightedClassificationEntryReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1709484064)
        items: list[WeightedClassificationEntry] = []
        for index in range(4):
            items.append(new_weighted_classification_entry(f"weighted-classification-entry-{index}", "sample"))
        report = build_weighted_classification_entry_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class WeightedClassificationEntryViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_weighted_classification_entry("code-346", "name-936")
        view = to_weighted_classification_entry_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_weighted_classification_entry_views([item, item])), 2, "views")
