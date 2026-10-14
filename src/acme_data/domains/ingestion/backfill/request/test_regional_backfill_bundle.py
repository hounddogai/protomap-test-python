"""Tests of regional backfill bundle."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.backfill.request.regional_backfill_bundle import (
    RegionalBackfillBundleStatus,
    default_regional_backfill_bundle_engine,
    new_memory_regional_backfill_bundle_store,
    new_regional_backfill_bundle,
)
from acme_data.kit.flags import new_registry


class RegionalBackfillBundleTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_regional_backfill_bundle("code-635", "title-303")
        self.assertEqual(item.status, RegionalBackfillBundleStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_review(self) -> None:
        item = new_regional_backfill_bundle("code-635", "title-303")
        try:
            item.move_to(RegionalBackfillBundleStatus.IN_REVIEW)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RegionalBackfillBundleStatus.IN_REVIEW, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_regional_backfill_bundle("code-635", "title-303")
        item.status = RegionalBackfillBundleStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(RegionalBackfillBundleStatus.OPEN)


class MemoryRegionalBackfillBundleStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_regional_backfill_bundle_store()
        item = new_regional_backfill_bundle("code-635", "title-303")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class RegionalBackfillBundleEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_regional_backfill_bundle_engine(new_registry())
        item = new_regional_backfill_bundle("code-635", "title-303")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
