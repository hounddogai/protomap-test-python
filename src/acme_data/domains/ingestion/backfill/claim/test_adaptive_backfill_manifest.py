"""Tests of adaptive backfill manifest."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.backfill.claim.adaptive_backfill_manifest import (
    AdaptiveBackfillManifestStatus,
    default_adaptive_backfill_manifest_engine,
    new_adaptive_backfill_manifest,
    new_memory_adaptive_backfill_manifest_store,
)
from acme_data.kit.flags import new_registry


class AdaptiveBackfillManifestTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_adaptive_backfill_manifest("code-582", "name-750")
        self.assertEqual(item.status, AdaptiveBackfillManifestStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_granted(self) -> None:
        item = new_adaptive_backfill_manifest("code-582", "name-750")
        try:
            item.move_to(AdaptiveBackfillManifestStatus.GRANTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, AdaptiveBackfillManifestStatus.GRANTED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_adaptive_backfill_manifest("code-582", "name-750")
        item.status = AdaptiveBackfillManifestStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(AdaptiveBackfillManifestStatus.REQUESTED)


class MemoryAdaptiveBackfillManifestStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_adaptive_backfill_manifest_store()
        item = new_adaptive_backfill_manifest("code-582", "name-750")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class AdaptiveBackfillManifestEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_adaptive_backfill_manifest_engine(new_registry())
        item = new_adaptive_backfill_manifest("code-582", "name-750")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
