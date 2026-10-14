"""Tests of weighted dimension digest."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.dimension.dimension_digest.weighted_dimension_digest import (
    WeightedDimensionDigestStatus,
    default_weighted_dimension_digest_engine,
    new_memory_weighted_dimension_digest_store,
    new_weighted_dimension_digest,
    to_weighted_dimension_digest_view,
    to_weighted_dimension_digest_views,
)
from acme_data.kit.flags import new_registry


class WeightedDimensionDigestTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_weighted_dimension_digest("code-598", "title-848")
        self.assertEqual(item.status, WeightedDimensionDigestStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_approved(self) -> None:
        item = new_weighted_dimension_digest("code-598", "title-848")
        try:
            item.move_to(WeightedDimensionDigestStatus.APPROVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, WeightedDimensionDigestStatus.APPROVED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_weighted_dimension_digest("code-598", "title-848")
        item.status = WeightedDimensionDigestStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(WeightedDimensionDigestStatus.PROPOSED)


class MemoryWeightedDimensionDigestStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_weighted_dimension_digest_store()
        item = new_weighted_dimension_digest("code-598", "title-848")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class WeightedDimensionDigestEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_weighted_dimension_digest_engine(new_registry())
        item = new_weighted_dimension_digest("code-598", "title-848")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class WeightedDimensionDigestViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_weighted_dimension_digest("code-598", "title-848")
        view = to_weighted_dimension_digest_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_weighted_dimension_digest_views([item, item])), 2, "views")
