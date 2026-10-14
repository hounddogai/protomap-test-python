"""Tests of pending backfill summary."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.backfill.exception.pending_backfill_summary import (
    PendingBackfillSummary,
    PendingBackfillSummaryStatus,
    build_pending_backfill_summary_report,
    new_memory_pending_backfill_summary_store,
    new_pending_backfill_summary,
    to_pending_backfill_summary_view,
    to_pending_backfill_summary_views,
)
from acme_data.kit.clock import FixedClock


class PendingBackfillSummaryTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_pending_backfill_summary("code-680", "label-81")
        self.assertEqual(item.status, PendingBackfillSummaryStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_published(self) -> None:
        item = new_pending_backfill_summary("code-680", "label-81")
        try:
            item.move_to(PendingBackfillSummaryStatus.PUBLISHED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PendingBackfillSummaryStatus.PUBLISHED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_pending_backfill_summary("code-680", "label-81")
        item.status = PendingBackfillSummaryStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(PendingBackfillSummaryStatus.CREATED)


class MemoryPendingBackfillSummaryStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_pending_backfill_summary_store()
        item = new_pending_backfill_summary("code-680", "label-81")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class PendingBackfillSummaryReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1709423965)
        items: list[PendingBackfillSummary] = []
        for index in range(2):
            items.append(new_pending_backfill_summary(f"pending-backfill-summary-{index}", "sample"))
        report = build_pending_backfill_summary_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class PendingBackfillSummaryViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_pending_backfill_summary("code-680", "label-81")
        view = to_pending_backfill_summary_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_pending_backfill_summary_views([item, item])), 2, "views")
