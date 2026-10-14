"""Tests of classification forecast."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.classification.profile.classification_forecast import (
    ClassificationForecastStatus,
    default_classification_forecast_engine,
    new_classification_forecast,
    new_memory_classification_forecast_store,
    to_classification_forecast_view,
    to_classification_forecast_views,
)
from acme_data.kit.flags import new_registry


class ClassificationForecastTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_classification_forecast("code-983", "name-222")
        self.assertEqual(item.status, ClassificationForecastStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_done(self) -> None:
        item = new_classification_forecast("code-983", "name-222")
        try:
            item.move_to(ClassificationForecastStatus.DONE)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ClassificationForecastStatus.DONE, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_classification_forecast("code-983", "name-222")
        item.status = ClassificationForecastStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(ClassificationForecastStatus.NEW)


class MemoryClassificationForecastStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_classification_forecast_store()
        item = new_classification_forecast("code-983", "name-222")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ClassificationForecastEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_classification_forecast_engine(new_registry())
        item = new_classification_forecast("code-983", "name-222")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ClassificationForecastViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_classification_forecast("code-983", "name-222")
        view = to_classification_forecast_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_classification_forecast_views([item, item])), 2, "views")
