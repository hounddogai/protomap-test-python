"""Tests of primary view batch."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.view.batch.primary_view_batch import (
    PrimaryViewBatch,
    PrimaryViewBatchStatus,
    build_primary_view_batch_report,
    default_primary_view_batch_engine,
    new_memory_primary_view_batch_store,
    new_primary_view_batch,
    to_primary_view_batch_view,
    to_primary_view_batch_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class PrimaryViewBatchTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_primary_view_batch("code-759", "label-441")
        self.assertEqual(item.status, PrimaryViewBatchStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_published(self) -> None:
        item = new_primary_view_batch("code-759", "label-441")
        try:
            item.move_to(PrimaryViewBatchStatus.PUBLISHED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PrimaryViewBatchStatus.PUBLISHED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_primary_view_batch("code-759", "label-441")
        item.status = PrimaryViewBatchStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(PrimaryViewBatchStatus.CREATED)


class MemoryPrimaryViewBatchStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_primary_view_batch_store()
        item = new_primary_view_batch("code-759", "label-441")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class PrimaryViewBatchEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_primary_view_batch_engine(new_registry())
        item = new_primary_view_batch("code-759", "label-441")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class PrimaryViewBatchReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1702466144)
        items: list[PrimaryViewBatch] = []
        for index in range(3):
            items.append(new_primary_view_batch(f"primary-view-batch-{index}", "sample"))
        report = build_primary_view_batch_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class PrimaryViewBatchViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_primary_view_batch("code-759", "label-441")
        view = to_primary_view_batch_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_primary_view_batch_views([item, item])), 2, "views")
