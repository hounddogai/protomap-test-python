"""Tests of export review."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.export_item.review.export_review import (
    ExportReviewStatus,
    default_export_review_engine,
    new_export_review,
    new_memory_export_review_store,
)
from acme_data.kit.flags import new_registry


class ExportReviewTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_export_review("code-474", "label-179")
        self.assertEqual(item.status, ExportReviewStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_warming(self) -> None:
        item = new_export_review("code-474", "label-179")
        try:
            item.move_to(ExportReviewStatus.WARMING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ExportReviewStatus.WARMING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_export_review("code-474", "label-179")
        item.status = ExportReviewStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(ExportReviewStatus.IDLE)


class MemoryExportReviewStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_export_review_store()
        item = new_export_review("code-474", "label-179")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ExportReviewEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_export_review_engine(new_registry())
        item = new_export_review("code-474", "label-179")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
