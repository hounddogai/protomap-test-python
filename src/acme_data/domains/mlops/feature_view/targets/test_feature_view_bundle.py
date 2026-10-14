"""Tests of feature view bundle."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.feature_view.targets.feature_view_bundle import (
    FeatureViewBundleStatus,
    default_feature_view_bundle_engine,
    new_feature_view_bundle,
    new_memory_feature_view_bundle_store,
    to_feature_view_bundle_view,
    to_feature_view_bundle_views,
)
from acme_data.kit.flags import new_registry


class FeatureViewBundleTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_feature_view_bundle("code-165", "name-526")
        self.assertEqual(item.status, FeatureViewBundleStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_approved(self) -> None:
        item = new_feature_view_bundle("code-165", "name-526")
        try:
            item.move_to(FeatureViewBundleStatus.APPROVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, FeatureViewBundleStatus.APPROVED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_feature_view_bundle("code-165", "name-526")
        item.status = FeatureViewBundleStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(FeatureViewBundleStatus.PROPOSED)


class MemoryFeatureViewBundleStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_feature_view_bundle_store()
        item = new_feature_view_bundle("code-165", "name-526")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class FeatureViewBundleEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_feature_view_bundle_engine(new_registry())
        item = new_feature_view_bundle("code-165", "name-526")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class FeatureViewBundleViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_feature_view_bundle("code-165", "name-526")
        view = to_feature_view_bundle_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_feature_view_bundle_views([item, item])), 2, "views")
