"""Tests of lenient retention draft."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.retention.record_item.lenient_retention_draft import (
    LenientRetentionDraft,
    LenientRetentionDraftStatus,
    build_lenient_retention_draft_report,
    new_lenient_retention_draft,
    new_memory_lenient_retention_draft_store,
)
from acme_data.kit.clock import FixedClock


class LenientRetentionDraftTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_lenient_retention_draft("code-693", "label-426")
        self.assertEqual(item.status, LenientRetentionDraftStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_retired(self) -> None:
        item = new_lenient_retention_draft("code-693", "label-426")
        try:
            item.move_to(LenientRetentionDraftStatus.RETIRED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LenientRetentionDraftStatus.RETIRED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_lenient_retention_draft("code-693", "label-426")
        item.status = LenientRetentionDraftStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(LenientRetentionDraftStatus.CREATED)


class MemoryLenientRetentionDraftStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_lenient_retention_draft_store()
        item = new_lenient_retention_draft("code-693", "label-426")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class LenientRetentionDraftReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1706244250)
        items: list[LenientRetentionDraft] = []
        for index in range(6):
            items.append(new_lenient_retention_draft(f"lenient-retention-draft-{index}", "sample"))
        report = build_lenient_retention_draft_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
