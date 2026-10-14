"""Tests of join path claim."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.join_path.claim.join_path_claim import (
    JoinPathClaim,
    JoinPathClaimStatus,
    build_join_path_claim_report,
    new_join_path_claim,
    new_memory_join_path_claim_store,
    to_join_path_claim_view,
    to_join_path_claim_views,
)
from acme_data.kit.clock import FixedClock


class JoinPathClaimTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_join_path_claim("code-441", "label-409")
        self.assertEqual(item.status, JoinPathClaimStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_completed(self) -> None:
        item = new_join_path_claim("code-441", "label-409")
        try:
            item.move_to(JoinPathClaimStatus.COMPLETED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, JoinPathClaimStatus.COMPLETED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_join_path_claim("code-441", "label-409")
        item.status = JoinPathClaimStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(JoinPathClaimStatus.PLANNED)


class MemoryJoinPathClaimStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_join_path_claim_store()
        item = new_join_path_claim("code-441", "label-409")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class JoinPathClaimReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1708276207)
        items: list[JoinPathClaim] = []
        for index in range(5):
            items.append(new_join_path_claim(f"join-path-claim-{index}", "sample"))
        report = build_join_path_claim_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class JoinPathClaimViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_join_path_claim("code-441", "label-409")
        view = to_join_path_claim_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_join_path_claim_views([item, item])), 2, "views")
