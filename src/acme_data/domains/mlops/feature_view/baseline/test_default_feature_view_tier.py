"""Tests of default feature view tier."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.feature_view.baseline.default_feature_view_tier import (
    DefaultFeatureViewTierStatus,
    default_default_feature_view_tier_engine,
    new_default_feature_view_tier,
    new_memory_default_feature_view_tier_store,
)


class DefaultFeatureViewTierTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_default_feature_view_tier("code-158", "label-125")
        self.assertEqual(item.status, DefaultFeatureViewTierStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_rejected(self) -> None:
        item = new_default_feature_view_tier("code-158", "label-125")
        try:
            item.move_to(DefaultFeatureViewTierStatus.REJECTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, DefaultFeatureViewTierStatus.REJECTED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_default_feature_view_tier("code-158", "label-125")
        item.status = DefaultFeatureViewTierStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(DefaultFeatureViewTierStatus.PROPOSED)


class MemoryDefaultFeatureViewTierStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_default_feature_view_tier_store()
        item = new_default_feature_view_tier("code-158", "label-125")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class DefaultFeatureViewTierEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_default_feature_view_tier_engine()
        item = new_default_feature_view_tier("code-158", "label-125")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
