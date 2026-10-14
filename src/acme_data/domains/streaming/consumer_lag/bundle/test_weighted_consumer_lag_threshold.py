"""Tests of weighted consumer lag threshold."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.consumer_lag.bundle.weighted_consumer_lag_threshold import (
    WeightedConsumerLagThresholdStatus,
    default_weighted_consumer_lag_threshold_engine,
    new_memory_weighted_consumer_lag_threshold_store,
    new_weighted_consumer_lag_threshold,
    to_weighted_consumer_lag_threshold_view,
    to_weighted_consumer_lag_threshold_views,
)
from acme_data.kit.flags import new_registry


class WeightedConsumerLagThresholdTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_weighted_consumer_lag_threshold("code-283", "label-296")
        self.assertEqual(item.status, WeightedConsumerLagThresholdStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_ready(self) -> None:
        item = new_weighted_consumer_lag_threshold("code-283", "label-296")
        try:
            item.move_to(WeightedConsumerLagThresholdStatus.READY)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, WeightedConsumerLagThresholdStatus.READY, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_weighted_consumer_lag_threshold("code-283", "label-296")
        item.status = WeightedConsumerLagThresholdStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(WeightedConsumerLagThresholdStatus.IDLE)


class MemoryWeightedConsumerLagThresholdStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_weighted_consumer_lag_threshold_store()
        item = new_weighted_consumer_lag_threshold("code-283", "label-296")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class WeightedConsumerLagThresholdEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_weighted_consumer_lag_threshold_engine(new_registry())
        item = new_weighted_consumer_lag_threshold("code-283", "label-296")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class WeightedConsumerLagThresholdViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_weighted_consumer_lag_threshold("code-283", "label-296")
        view = to_weighted_consumer_lag_threshold_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_weighted_consumer_lag_threshold_views([item, item])), 2, "views")
