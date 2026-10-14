"""Tests of tiered storage tier forecast."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.storage_tier.score.tiered_storage_tier_forecast import (
    TieredStorageTierForecastStatus,
    default_tiered_storage_tier_forecast_engine,
    new_memory_tiered_storage_tier_forecast_store,
    new_tiered_storage_tier_forecast,
)


class TieredStorageTierForecastTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_tiered_storage_tier_forecast("code-961", "name-966")
        self.assertEqual(item.status, TieredStorageTierForecastStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_validated(self) -> None:
        item = new_tiered_storage_tier_forecast("code-961", "name-966")
        try:
            item.move_to(TieredStorageTierForecastStatus.VALIDATED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, TieredStorageTierForecastStatus.VALIDATED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_tiered_storage_tier_forecast("code-961", "name-966")
        item.status = TieredStorageTierForecastStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(TieredStorageTierForecastStatus.CREATED)


class MemoryTieredStorageTierForecastStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_tiered_storage_tier_forecast_store()
        item = new_tiered_storage_tier_forecast("code-961", "name-966")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class TieredStorageTierForecastEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_tiered_storage_tier_forecast_engine()
        item = new_tiered_storage_tier_forecast("code-961", "name-966")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
