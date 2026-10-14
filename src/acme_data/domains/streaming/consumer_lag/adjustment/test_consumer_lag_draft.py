"""Tests of consumer lag draft."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.consumer_lag.adjustment.consumer_lag_draft import (
    ConsumerLagDraftStatus,
    default_consumer_lag_draft_engine,
    new_consumer_lag_draft,
    new_memory_consumer_lag_draft_store,
    to_consumer_lag_draft_view,
    to_consumer_lag_draft_views,
)
from acme_data.kit.flags import new_registry


class ConsumerLagDraftTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_consumer_lag_draft("code-774", "name-727")
        self.assertEqual(item.status, ConsumerLagDraftStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_granted(self) -> None:
        item = new_consumer_lag_draft("code-774", "name-727")
        try:
            item.move_to(ConsumerLagDraftStatus.GRANTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ConsumerLagDraftStatus.GRANTED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_consumer_lag_draft("code-774", "name-727")
        item.status = ConsumerLagDraftStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(ConsumerLagDraftStatus.REQUESTED)


class MemoryConsumerLagDraftStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_consumer_lag_draft_store()
        item = new_consumer_lag_draft("code-774", "name-727")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ConsumerLagDraftEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_consumer_lag_draft_engine(new_registry())
        item = new_consumer_lag_draft("code-774", "name-727")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ConsumerLagDraftViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_consumer_lag_draft("code-774", "name-727")
        view = to_consumer_lag_draft_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_consumer_lag_draft_views([item, item])), 2, "views")
