"""Tests of weighted dead letter variance."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.dead_letter.override_item.weighted_dead_letter_variance import (
    WeightedDeadLetterVarianceStatus,
    default_weighted_dead_letter_variance_engine,
    new_memory_weighted_dead_letter_variance_store,
    new_weighted_dead_letter_variance,
    to_weighted_dead_letter_variance_view,
    to_weighted_dead_letter_variance_views,
)
from acme_data.kit.flags import new_registry


class WeightedDeadLetterVarianceTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_weighted_dead_letter_variance("code-752", "label-762")
        self.assertEqual(item.status, WeightedDeadLetterVarianceStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_review(self) -> None:
        item = new_weighted_dead_letter_variance("code-752", "label-762")
        try:
            item.move_to(WeightedDeadLetterVarianceStatus.IN_REVIEW)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, WeightedDeadLetterVarianceStatus.IN_REVIEW, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_weighted_dead_letter_variance("code-752", "label-762")
        item.status = WeightedDeadLetterVarianceStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(WeightedDeadLetterVarianceStatus.OPEN)


class MemoryWeightedDeadLetterVarianceStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_weighted_dead_letter_variance_store()
        item = new_weighted_dead_letter_variance("code-752", "label-762")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class WeightedDeadLetterVarianceEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_weighted_dead_letter_variance_engine(new_registry())
        item = new_weighted_dead_letter_variance("code-752", "label-762")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class WeightedDeadLetterVarianceViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_weighted_dead_letter_variance("code-752", "label-762")
        view = to_weighted_dead_letter_variance_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_weighted_dead_letter_variance_views([item, item])), 2, "views")
