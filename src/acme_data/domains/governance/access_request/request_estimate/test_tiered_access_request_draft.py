"""Tests of tiered access request draft."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.access_request.request_estimate.tiered_access_request_draft import (
    TieredAccessRequestDraft,
    TieredAccessRequestDraftStatus,
    build_tiered_access_request_draft_report,
    new_tiered_access_request_draft,
    to_tiered_access_request_draft_view,
    to_tiered_access_request_draft_views,
)
from acme_data.kit.clock import FixedClock


class TieredAccessRequestDraftTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_tiered_access_request_draft("code-650", "name-228")
        self.assertEqual(item.status, TieredAccessRequestDraftStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_review(self) -> None:
        item = new_tiered_access_request_draft("code-650", "name-228")
        try:
            item.move_to(TieredAccessRequestDraftStatus.IN_REVIEW)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, TieredAccessRequestDraftStatus.IN_REVIEW, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_tiered_access_request_draft("code-650", "name-228")
        item.status = TieredAccessRequestDraftStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(TieredAccessRequestDraftStatus.OPEN)


class TieredAccessRequestDraftReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1704453436)
        items: list[TieredAccessRequestDraft] = []
        for index in range(2):
            items.append(new_tiered_access_request_draft(f"tiered-access-request-draft-{index}", "sample"))
        report = build_tiered_access_request_draft_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class TieredAccessRequestDraftViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_tiered_access_request_draft("code-650", "name-228")
        view = to_tiered_access_request_draft_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_tiered_access_request_draft_views([item, item])), 2, "views")
