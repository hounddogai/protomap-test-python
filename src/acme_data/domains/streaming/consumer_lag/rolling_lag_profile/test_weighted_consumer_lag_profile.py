"""Tests of weighted consumer lag profile."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.consumer_lag.rolling_lag_profile.weighted_consumer_lag_profile import (
    WeightedConsumerLagProfileStatus,
    new_memory_weighted_consumer_lag_profile_store,
    new_weighted_consumer_lag_profile,
    to_weighted_consumer_lag_profile_view,
    to_weighted_consumer_lag_profile_views,
)


class WeightedConsumerLagProfileTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_weighted_consumer_lag_profile("code-525", "name-221")
        self.assertEqual(item.status, WeightedConsumerLagProfileStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_granted(self) -> None:
        item = new_weighted_consumer_lag_profile("code-525", "name-221")
        try:
            item.move_to(WeightedConsumerLagProfileStatus.GRANTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, WeightedConsumerLagProfileStatus.GRANTED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_weighted_consumer_lag_profile("code-525", "name-221")
        item.status = WeightedConsumerLagProfileStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(WeightedConsumerLagProfileStatus.REQUESTED)


class MemoryWeightedConsumerLagProfileStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_weighted_consumer_lag_profile_store()
        item = new_weighted_consumer_lag_profile("code-525", "name-221")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class WeightedConsumerLagProfileViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_weighted_consumer_lag_profile("code-525", "name-221")
        view = to_weighted_consumer_lag_profile_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_weighted_consumer_lag_profile_views([item, item])), 2, "views")
