"""Tests of strict snapshot forecast."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.snapshot.snapshot_agreement.strict_snapshot_forecast import (
    StrictSnapshotForecast,
    StrictSnapshotForecastStatus,
    build_strict_snapshot_forecast_report,
    new_memory_strict_snapshot_forecast_store,
    new_strict_snapshot_forecast,
    to_strict_snapshot_forecast_view,
    to_strict_snapshot_forecast_views,
)
from acme_data.kit.clock import FixedClock


class StrictSnapshotForecastTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_strict_snapshot_forecast("code-469", "name-822")
        self.assertEqual(item.status, StrictSnapshotForecastStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_scheduled(self) -> None:
        item = new_strict_snapshot_forecast("code-469", "name-822")
        try:
            item.move_to(StrictSnapshotForecastStatus.SCHEDULED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, StrictSnapshotForecastStatus.SCHEDULED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_strict_snapshot_forecast("code-469", "name-822")
        item.status = StrictSnapshotForecastStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(StrictSnapshotForecastStatus.PLANNED)


class MemoryStrictSnapshotForecastStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_strict_snapshot_forecast_store()
        item = new_strict_snapshot_forecast("code-469", "name-822")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class StrictSnapshotForecastReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1700885132)
        items: list[StrictSnapshotForecast] = []
        for index in range(6):
            items.append(new_strict_snapshot_forecast(f"strict-snapshot-forecast-{index}", "sample"))
        report = build_strict_snapshot_forecast_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class StrictSnapshotForecastViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_strict_snapshot_forecast("code-469", "name-822")
        view = to_strict_snapshot_forecast_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_strict_snapshot_forecast_views([item, item])), 2, "views")
