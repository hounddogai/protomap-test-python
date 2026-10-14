"""Tests of weighted mapping metric."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.mapping.metric.weighted_mapping_metric import (
    WeightedMappingMetricStatus,
    new_memory_weighted_mapping_metric_store,
    new_weighted_mapping_metric,
)


class WeightedMappingMetricTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_weighted_mapping_metric("code-438", "title-846")
        self.assertEqual(item.status, WeightedMappingMetricStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_progress(self) -> None:
        item = new_weighted_mapping_metric("code-438", "title-846")
        try:
            item.move_to(WeightedMappingMetricStatus.IN_PROGRESS)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, WeightedMappingMetricStatus.IN_PROGRESS, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_weighted_mapping_metric("code-438", "title-846")
        item.status = WeightedMappingMetricStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(WeightedMappingMetricStatus.PLANNED)


class MemoryWeightedMappingMetricStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_weighted_mapping_metric_store()
        item = new_weighted_mapping_metric("code-438", "title-846")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")
