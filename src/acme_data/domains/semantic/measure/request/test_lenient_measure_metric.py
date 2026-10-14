"""Tests of lenient measure metric."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.measure.request.lenient_measure_metric import (
    LenientMeasureMetricStatus,
    new_lenient_measure_metric,
    new_memory_lenient_measure_metric_store,
)


class LenientMeasureMetricTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_lenient_measure_metric("code-236", "label-935")
        self.assertEqual(item.status, LenientMeasureMetricStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_revoked(self) -> None:
        item = new_lenient_measure_metric("code-236", "label-935")
        try:
            item.move_to(LenientMeasureMetricStatus.REVOKED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LenientMeasureMetricStatus.REVOKED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_lenient_measure_metric("code-236", "label-935")
        item.status = LenientMeasureMetricStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(LenientMeasureMetricStatus.REQUESTED)


class MemoryLenientMeasureMetricStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_lenient_measure_metric_store()
        item = new_lenient_measure_metric("code-236", "label-935")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")
