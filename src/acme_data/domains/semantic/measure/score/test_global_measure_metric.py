"""Tests of global measure metric."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.measure.score.global_measure_metric import (
    GlobalMeasureMetricStatus,
    default_global_measure_metric_engine,
    new_global_measure_metric,
    new_memory_global_measure_metric_store,
    to_global_measure_metric_view,
    to_global_measure_metric_views,
)
from acme_data.kit.flags import new_registry


class GlobalMeasureMetricTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_global_measure_metric("code-623", "name-975")
        self.assertEqual(item.status, GlobalMeasureMetricStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_scheduled(self) -> None:
        item = new_global_measure_metric("code-623", "name-975")
        try:
            item.move_to(GlobalMeasureMetricStatus.SCHEDULED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, GlobalMeasureMetricStatus.SCHEDULED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_global_measure_metric("code-623", "name-975")
        item.status = GlobalMeasureMetricStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(GlobalMeasureMetricStatus.PLANNED)


class MemoryGlobalMeasureMetricStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_global_measure_metric_store()
        item = new_global_measure_metric("code-623", "name-975")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class GlobalMeasureMetricEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_global_measure_metric_engine(new_registry())
        item = new_global_measure_metric("code-623", "name-975")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class GlobalMeasureMetricViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_global_measure_metric("code-623", "name-975")
        view = to_global_measure_metric_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_global_measure_metric_views([item, item])), 2, "views")
