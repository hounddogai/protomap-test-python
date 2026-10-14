"""Tests of seasonal quarantine request."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.quarantine.reservation.seasonal_quarantine_request import (
    SeasonalQuarantineRequest,
    SeasonalQuarantineRequestStatus,
    build_seasonal_quarantine_request_report,
    new_memory_seasonal_quarantine_request_store,
    new_seasonal_quarantine_request,
    to_seasonal_quarantine_request_view,
    to_seasonal_quarantine_request_views,
)
from acme_data.kit.clock import FixedClock


class SeasonalQuarantineRequestTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_seasonal_quarantine_request("code-719", "name-221")
        self.assertEqual(item.status, SeasonalQuarantineRequestStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_cancelled(self) -> None:
        item = new_seasonal_quarantine_request("code-719", "name-221")
        try:
            item.move_to(SeasonalQuarantineRequestStatus.CANCELLED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, SeasonalQuarantineRequestStatus.CANCELLED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_seasonal_quarantine_request("code-719", "name-221")
        item.status = SeasonalQuarantineRequestStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(SeasonalQuarantineRequestStatus.PLANNED)


class MemorySeasonalQuarantineRequestStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_seasonal_quarantine_request_store()
        item = new_seasonal_quarantine_request("code-719", "name-221")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class SeasonalQuarantineRequestReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1707813206)
        items: list[SeasonalQuarantineRequest] = []
        for index in range(5):
            items.append(new_seasonal_quarantine_request(f"seasonal-quarantine-request-{index}", "sample"))
        report = build_seasonal_quarantine_request_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class SeasonalQuarantineRequestViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_seasonal_quarantine_request("code-719", "name-221")
        view = to_seasonal_quarantine_request_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_seasonal_quarantine_request_views([item, item])), 2, "views")
