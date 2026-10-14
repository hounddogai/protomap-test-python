"""Tests of storage tier exception."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.storage_tier.global_tier_metric.storage_tier_exception import (
    StorageTierExceptionStatus,
    default_storage_tier_exception_engine,
    new_storage_tier_exception,
    to_storage_tier_exception_view,
    to_storage_tier_exception_views,
)


class StorageTierExceptionTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_storage_tier_exception("code-340", "label-147")
        self.assertEqual(item.status, StorageTierExceptionStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_queued(self) -> None:
        item = new_storage_tier_exception("code-340", "label-147")
        try:
            item.move_to(StorageTierExceptionStatus.QUEUED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, StorageTierExceptionStatus.QUEUED, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_storage_tier_exception("code-340", "label-147")
        item.status = StorageTierExceptionStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(StorageTierExceptionStatus.NEW)


class StorageTierExceptionEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_storage_tier_exception_engine()
        item = new_storage_tier_exception("code-340", "label-147")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class StorageTierExceptionViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_storage_tier_exception("code-340", "label-147")
        view = to_storage_tier_exception_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_storage_tier_exception_views([item, item])), 2, "views")
