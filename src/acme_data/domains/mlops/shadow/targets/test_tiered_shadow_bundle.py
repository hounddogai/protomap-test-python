"""Tests of tiered shadow bundle."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.shadow.targets.tiered_shadow_bundle import (
    TieredShadowBundleStatus,
    default_tiered_shadow_bundle_engine,
    new_memory_tiered_shadow_bundle_store,
    new_tiered_shadow_bundle,
    to_tiered_shadow_bundle_view,
    to_tiered_shadow_bundle_views,
)


class TieredShadowBundleTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_tiered_shadow_bundle("code-268", "title-900")
        self.assertEqual(item.status, TieredShadowBundleStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_published(self) -> None:
        item = new_tiered_shadow_bundle("code-268", "title-900")
        try:
            item.move_to(TieredShadowBundleStatus.PUBLISHED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, TieredShadowBundleStatus.PUBLISHED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_tiered_shadow_bundle("code-268", "title-900")
        item.status = TieredShadowBundleStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(TieredShadowBundleStatus.CREATED)


class MemoryTieredShadowBundleStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_tiered_shadow_bundle_store()
        item = new_tiered_shadow_bundle("code-268", "title-900")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class TieredShadowBundleEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_tiered_shadow_bundle_engine()
        item = new_tiered_shadow_bundle("code-268", "title-900")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class TieredShadowBundleViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_tiered_shadow_bundle("code-268", "title-900")
        view = to_tiered_shadow_bundle_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_tiered_shadow_bundle_views([item, item])), 2, "views")
