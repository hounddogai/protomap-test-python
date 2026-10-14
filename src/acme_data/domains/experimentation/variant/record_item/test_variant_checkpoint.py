"""Tests of variant checkpoint."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.variant.record_item.variant_checkpoint import (
    VariantCheckpointStatus,
    default_variant_checkpoint_engine,
    new_memory_variant_checkpoint_store,
    new_variant_checkpoint,
    to_variant_checkpoint_view,
    to_variant_checkpoint_views,
)
from acme_data.kit.flags import new_registry


class VariantCheckpointTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_variant_checkpoint("code-322", "title-706")
        self.assertEqual(item.status, VariantCheckpointStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_validated(self) -> None:
        item = new_variant_checkpoint("code-322", "title-706")
        try:
            item.move_to(VariantCheckpointStatus.VALIDATED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, VariantCheckpointStatus.VALIDATED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_variant_checkpoint("code-322", "title-706")
        item.status = VariantCheckpointStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(VariantCheckpointStatus.CREATED)


class MemoryVariantCheckpointStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_variant_checkpoint_store()
        item = new_variant_checkpoint("code-322", "title-706")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class VariantCheckpointEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_variant_checkpoint_engine(new_registry())
        item = new_variant_checkpoint("code-322", "title-706")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class VariantCheckpointViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_variant_checkpoint("code-322", "title-706")
        view = to_variant_checkpoint_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_variant_checkpoint_views([item, item])), 2, "views")
