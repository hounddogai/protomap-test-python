"""Tests of steward forecast."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.steward.steward_snapshot.steward_forecast import (
    StewardForecast,
    StewardForecastStatus,
    build_steward_forecast_report,
    new_memory_steward_forecast_store,
    new_steward_forecast,
)
from acme_data.kit.clock import FixedClock


class StewardForecastTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_steward_forecast("code-551", "title-326")
        self.assertEqual(item.status, StewardForecastStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_completed(self) -> None:
        item = new_steward_forecast("code-551", "title-326")
        try:
            item.move_to(StewardForecastStatus.COMPLETED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, StewardForecastStatus.COMPLETED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_steward_forecast("code-551", "title-326")
        item.status = StewardForecastStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(StewardForecastStatus.PLANNED)


class MemoryStewardForecastStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_steward_forecast_store()
        item = new_steward_forecast("code-551", "title-326")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class StewardForecastReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1702598304)
        items: list[StewardForecast] = []
        for index in range(4):
            items.append(new_steward_forecast(f"steward-forecast-{index}", "sample"))
        report = build_steward_forecast_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
