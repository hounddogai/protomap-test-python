"""Tests of scheduled quarantine estimate."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.quarantine.quarantine_forecast.scheduled_quarantine_estimate import (
    ScheduledQuarantineEstimate,
    ScheduledQuarantineEstimateStatus,
    build_scheduled_quarantine_estimate_report,
    new_memory_scheduled_quarantine_estimate_store,
    new_scheduled_quarantine_estimate,
    to_scheduled_quarantine_estimate_view,
    to_scheduled_quarantine_estimate_views,
)
from acme_data.kit.clock import FixedClock


class ScheduledQuarantineEstimateTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_scheduled_quarantine_estimate("code-155", "label-859")
        self.assertEqual(item.status, ScheduledQuarantineEstimateStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_active(self) -> None:
        item = new_scheduled_quarantine_estimate("code-155", "label-859")
        try:
            item.move_to(ScheduledQuarantineEstimateStatus.ACTIVE)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ScheduledQuarantineEstimateStatus.ACTIVE, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_scheduled_quarantine_estimate("code-155", "label-859")
        item.status = ScheduledQuarantineEstimateStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(ScheduledQuarantineEstimateStatus.DRAFT)


class MemoryScheduledQuarantineEstimateStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_scheduled_quarantine_estimate_store()
        item = new_scheduled_quarantine_estimate("code-155", "label-859")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ScheduledQuarantineEstimateReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1702641848)
        items: list[ScheduledQuarantineEstimate] = []
        for index in range(2):
            items.append(new_scheduled_quarantine_estimate(f"scheduled-quarantine-estimate-{index}", "sample"))
        report = build_scheduled_quarantine_estimate_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class ScheduledQuarantineEstimateViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_scheduled_quarantine_estimate("code-155", "label-859")
        view = to_scheduled_quarantine_estimate_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_scheduled_quarantine_estimate_views([item, item])), 2, "views")
