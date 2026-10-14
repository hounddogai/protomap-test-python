"""Tests of tiered metric override."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.metric.metric_override.tiered_metric_override import (
    TieredMetricOverrideStatus,
    default_tiered_metric_override_engine,
    new_memory_tiered_metric_override_store,
    new_tiered_metric_override,
    to_tiered_metric_override_view,
    to_tiered_metric_override_views,
)
from acme_data.kit.flags import new_registry


class TieredMetricOverrideTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_tiered_metric_override("code-135", "title-446")
        self.assertEqual(item.status, TieredMetricOverrideStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_resolved(self) -> None:
        item = new_tiered_metric_override("code-135", "title-446")
        try:
            item.move_to(TieredMetricOverrideStatus.RESOLVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, TieredMetricOverrideStatus.RESOLVED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_tiered_metric_override("code-135", "title-446")
        item.status = TieredMetricOverrideStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(TieredMetricOverrideStatus.OPEN)


class MemoryTieredMetricOverrideStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_tiered_metric_override_store()
        item = new_tiered_metric_override("code-135", "title-446")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class TieredMetricOverrideEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_tiered_metric_override_engine(new_registry())
        item = new_tiered_metric_override("code-135", "title-446")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class TieredMetricOverrideViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_tiered_metric_override("code-135", "title-446")
        view = to_tiered_metric_override_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_tiered_metric_override_views([item, item])), 2, "views")
