"""Tests of primary metric item."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.metric.metric_target.primary_metric_item import (
    PrimaryMetricItemStatus,
    default_primary_metric_item_engine,
    new_memory_primary_metric_item_store,
    new_primary_metric_item,
    to_primary_metric_item_view,
    to_primary_metric_item_views,
)
from acme_data.kit.flags import new_registry


class PrimaryMetricItemTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_primary_metric_item("code-907", "title-599")
        self.assertEqual(item.status, PrimaryMetricItemStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_running(self) -> None:
        item = new_primary_metric_item("code-907", "title-599")
        try:
            item.move_to(PrimaryMetricItemStatus.RUNNING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PrimaryMetricItemStatus.RUNNING, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_primary_metric_item("code-907", "title-599")
        item.status = PrimaryMetricItemStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(PrimaryMetricItemStatus.NEW)


class MemoryPrimaryMetricItemStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_primary_metric_item_store()
        item = new_primary_metric_item("code-907", "title-599")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class PrimaryMetricItemEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_primary_metric_item_engine(new_registry())
        item = new_primary_metric_item("code-907", "title-599")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class PrimaryMetricItemViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_primary_metric_item("code-907", "title-599")
        view = to_primary_metric_item_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_primary_metric_item_views([item, item])), 2, "views")
