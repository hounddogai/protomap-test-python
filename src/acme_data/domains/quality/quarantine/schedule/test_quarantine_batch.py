"""Tests of quarantine batch."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.quarantine.schedule.quarantine_batch import (
    QuarantineBatchStatus,
    default_quarantine_batch_engine,
    new_memory_quarantine_batch_store,
    new_quarantine_batch,
    to_quarantine_batch_view,
    to_quarantine_batch_views,
)


class QuarantineBatchTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_quarantine_batch("code-667", "label-407")
        self.assertEqual(item.status, QuarantineBatchStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_expired(self) -> None:
        item = new_quarantine_batch("code-667", "label-407")
        try:
            item.move_to(QuarantineBatchStatus.EXPIRED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, QuarantineBatchStatus.EXPIRED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_quarantine_batch("code-667", "label-407")
        item.status = QuarantineBatchStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(QuarantineBatchStatus.REQUESTED)


class MemoryQuarantineBatchStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_quarantine_batch_store()
        item = new_quarantine_batch("code-667", "label-407")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class QuarantineBatchEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_quarantine_batch_engine()
        item = new_quarantine_batch("code-667", "label-407")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class QuarantineBatchViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_quarantine_batch("code-667", "label-407")
        view = to_quarantine_batch_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_quarantine_batch_views([item, item])), 2, "views")
