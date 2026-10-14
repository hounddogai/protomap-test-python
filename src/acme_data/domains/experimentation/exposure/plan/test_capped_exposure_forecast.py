"""Tests of capped exposure forecast."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.exposure.plan.capped_exposure_forecast import (
    CappedExposureForecastStatus,
    new_capped_exposure_forecast,
    new_memory_capped_exposure_forecast_store,
)


class CappedExposureForecastTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_capped_exposure_forecast("code-849", "title-312")
        self.assertEqual(item.status, CappedExposureForecastStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_rejected(self) -> None:
        item = new_capped_exposure_forecast("code-849", "title-312")
        try:
            item.move_to(CappedExposureForecastStatus.REJECTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, CappedExposureForecastStatus.REJECTED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_capped_exposure_forecast("code-849", "title-312")
        item.status = CappedExposureForecastStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(CappedExposureForecastStatus.PROPOSED)


class MemoryCappedExposureForecastStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_capped_exposure_forecast_store()
        item = new_capped_exposure_forecast("code-849", "title-312")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")
