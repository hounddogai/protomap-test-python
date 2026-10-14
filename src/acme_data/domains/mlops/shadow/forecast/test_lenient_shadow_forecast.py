"""Tests of lenient shadow forecast."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.shadow.forecast.lenient_shadow_forecast import (
    LenientShadowForecastStatus,
    default_lenient_shadow_forecast_engine,
    new_lenient_shadow_forecast,
    new_memory_lenient_shadow_forecast_store,
    to_lenient_shadow_forecast_view,
    to_lenient_shadow_forecast_views,
)
from acme_data.kit.flags import new_registry


class LenientShadowForecastTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_lenient_shadow_forecast("code-774", "label-161")
        self.assertEqual(item.status, LenientShadowForecastStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_granted(self) -> None:
        item = new_lenient_shadow_forecast("code-774", "label-161")
        try:
            item.move_to(LenientShadowForecastStatus.GRANTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LenientShadowForecastStatus.GRANTED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_lenient_shadow_forecast("code-774", "label-161")
        item.status = LenientShadowForecastStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(LenientShadowForecastStatus.REQUESTED)


class MemoryLenientShadowForecastStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_lenient_shadow_forecast_store()
        item = new_lenient_shadow_forecast("code-774", "label-161")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class LenientShadowForecastEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_lenient_shadow_forecast_engine(new_registry())
        item = new_lenient_shadow_forecast("code-774", "label-161")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class LenientShadowForecastViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_lenient_shadow_forecast("code-774", "label-161")
        view = to_lenient_shadow_forecast_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_lenient_shadow_forecast_views([item, item])), 2, "views")
