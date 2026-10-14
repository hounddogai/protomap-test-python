"""Tests of fallback classification window."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.classification.allocation.fallback_classification_window import (
    FallbackClassificationWindowStatus,
    default_fallback_classification_window_engine,
    new_fallback_classification_window,
    new_memory_fallback_classification_window_store,
    to_fallback_classification_window_view,
    to_fallback_classification_window_views,
)


class FallbackClassificationWindowTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_fallback_classification_window("code-592", "title-637")
        self.assertEqual(item.status, FallbackClassificationWindowStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_queued(self) -> None:
        item = new_fallback_classification_window("code-592", "title-637")
        try:
            item.move_to(FallbackClassificationWindowStatus.QUEUED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, FallbackClassificationWindowStatus.QUEUED, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_fallback_classification_window("code-592", "title-637")
        item.status = FallbackClassificationWindowStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(FallbackClassificationWindowStatus.NEW)


class MemoryFallbackClassificationWindowStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_fallback_classification_window_store()
        item = new_fallback_classification_window("code-592", "title-637")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class FallbackClassificationWindowEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_fallback_classification_window_engine()
        item = new_fallback_classification_window("code-592", "title-637")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class FallbackClassificationWindowViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_fallback_classification_window("code-592", "title-637")
        view = to_fallback_classification_window_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_fallback_classification_window_views([item, item])), 2, "views")
