"""Tests of rolling consumer lag digest."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.consumer_lag.primary_lag_checkpoint.rolling_consumer_lag_digest import (
    RollingConsumerLagDigestStatus,
    default_rolling_consumer_lag_digest_engine,
    new_memory_rolling_consumer_lag_digest_store,
    new_rolling_consumer_lag_digest,
    to_rolling_consumer_lag_digest_view,
    to_rolling_consumer_lag_digest_views,
)
from acme_data.kit.flags import new_registry


class RollingConsumerLagDigestTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_rolling_consumer_lag_digest("code-741", "name-10")
        self.assertEqual(item.status, RollingConsumerLagDigestStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_completed(self) -> None:
        item = new_rolling_consumer_lag_digest("code-741", "name-10")
        try:
            item.move_to(RollingConsumerLagDigestStatus.COMPLETED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RollingConsumerLagDigestStatus.COMPLETED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_rolling_consumer_lag_digest("code-741", "name-10")
        item.status = RollingConsumerLagDigestStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(RollingConsumerLagDigestStatus.PLANNED)


class MemoryRollingConsumerLagDigestStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_rolling_consumer_lag_digest_store()
        item = new_rolling_consumer_lag_digest("code-741", "name-10")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class RollingConsumerLagDigestEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_rolling_consumer_lag_digest_engine(new_registry())
        item = new_rolling_consumer_lag_digest("code-741", "name-10")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class RollingConsumerLagDigestViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_rolling_consumer_lag_digest("code-741", "name-10")
        view = to_rolling_consumer_lag_digest_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_rolling_consumer_lag_digest_views([item, item])), 2, "views")
