"""Tests of fallback steward review."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.steward.rule.fallback_steward_review import (
    FallbackStewardReviewStatus,
    default_fallback_steward_review_engine,
    new_fallback_steward_review,
    new_memory_fallback_steward_review_store,
    to_fallback_steward_review_view,
    to_fallback_steward_review_views,
)
from acme_data.kit.flags import new_registry


class FallbackStewardReviewTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_fallback_steward_review("code-532", "label-566")
        self.assertEqual(item.status, FallbackStewardReviewStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_granted(self) -> None:
        item = new_fallback_steward_review("code-532", "label-566")
        try:
            item.move_to(FallbackStewardReviewStatus.GRANTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, FallbackStewardReviewStatus.GRANTED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_fallback_steward_review("code-532", "label-566")
        item.status = FallbackStewardReviewStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(FallbackStewardReviewStatus.REQUESTED)


class MemoryFallbackStewardReviewStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_fallback_steward_review_store()
        item = new_fallback_steward_review("code-532", "label-566")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class FallbackStewardReviewEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_fallback_steward_review_engine(new_registry())
        item = new_fallback_steward_review("code-532", "label-566")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class FallbackStewardReviewViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_fallback_steward_review("code-532", "label-566")
        view = to_fallback_steward_review_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_fallback_steward_review_views([item, item])), 2, "views")
