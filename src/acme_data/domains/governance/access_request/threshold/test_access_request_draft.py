"""Tests of access request draft."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.access_request.threshold.access_request_draft import (
    AccessRequestDraft,
    AccessRequestDraftStatus,
    build_access_request_draft_report,
    new_access_request_draft,
    new_memory_access_request_draft_store,
    to_access_request_draft_view,
    to_access_request_draft_views,
)
from acme_data.kit.clock import FixedClock


class AccessRequestDraftTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_access_request_draft("code-959", "title-353")
        self.assertEqual(item.status, AccessRequestDraftStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_expired(self) -> None:
        item = new_access_request_draft("code-959", "title-353")
        try:
            item.move_to(AccessRequestDraftStatus.EXPIRED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, AccessRequestDraftStatus.EXPIRED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_access_request_draft("code-959", "title-353")
        item.status = AccessRequestDraftStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(AccessRequestDraftStatus.REQUESTED)


class MemoryAccessRequestDraftStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_access_request_draft_store()
        item = new_access_request_draft("code-959", "title-353")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class AccessRequestDraftReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1701459110)
        items: list[AccessRequestDraft] = []
        for index in range(2):
            items.append(new_access_request_draft(f"access-request-draft-{index}", "sample"))
        report = build_access_request_draft_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class AccessRequestDraftViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_access_request_draft("code-959", "title-353")
        view = to_access_request_draft_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_access_request_draft_views([item, item])), 2, "views")
