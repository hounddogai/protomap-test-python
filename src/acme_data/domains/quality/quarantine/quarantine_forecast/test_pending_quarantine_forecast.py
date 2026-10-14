"""Tests of pending quarantine forecast."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.quarantine.quarantine_forecast.pending_quarantine_forecast import (
    PendingQuarantineForecastStatus,
    default_pending_quarantine_forecast_engine,
    new_memory_pending_quarantine_forecast_store,
    new_pending_quarantine_forecast,
    to_pending_quarantine_forecast_view,
    to_pending_quarantine_forecast_views,
)
from acme_data.kit.flags import new_registry


class PendingQuarantineForecastTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_pending_quarantine_forecast("code-687", "title-550")
        self.assertEqual(item.status, PendingQuarantineForecastStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_closed(self) -> None:
        item = new_pending_quarantine_forecast("code-687", "title-550")
        try:
            item.move_to(PendingQuarantineForecastStatus.CLOSED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PendingQuarantineForecastStatus.CLOSED, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_pending_quarantine_forecast("code-687", "title-550")
        item.status = PendingQuarantineForecastStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(PendingQuarantineForecastStatus.DRAFT)


class MemoryPendingQuarantineForecastStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_pending_quarantine_forecast_store()
        item = new_pending_quarantine_forecast("code-687", "title-550")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class PendingQuarantineForecastEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_pending_quarantine_forecast_engine(new_registry())
        item = new_pending_quarantine_forecast("code-687", "title-550")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class PendingQuarantineForecastViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_pending_quarantine_forecast("code-687", "title-550")
        view = to_pending_quarantine_forecast_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_pending_quarantine_forecast_views([item, item])), 2, "views")
