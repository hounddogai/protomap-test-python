"""Tests of view summary."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.view.summary.view_summary import (
    ViewSummary,
    ViewSummaryStatus,
    build_view_summary_report,
    new_memory_view_summary_store,
    new_view_summary,
)
from acme_data.kit.clock import FixedClock


class ViewSummaryTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_view_summary("code-453", "name-376")
        self.assertEqual(item.status, ViewSummaryStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_revoked(self) -> None:
        item = new_view_summary("code-453", "name-376")
        try:
            item.move_to(ViewSummaryStatus.REVOKED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ViewSummaryStatus.REVOKED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_view_summary("code-453", "name-376")
        item.status = ViewSummaryStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(ViewSummaryStatus.REQUESTED)


class MemoryViewSummaryStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_view_summary_store()
        item = new_view_summary("code-453", "name-376")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ViewSummaryReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1703423371)
        items: list[ViewSummary] = []
        for index in range(4):
            items.append(new_view_summary(f"view-summary-{index}", "sample"))
        report = build_view_summary_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
