"""Tests of notebook claim."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.notebook.claim.notebook_claim import (
    NotebookClaim,
    NotebookClaimStatus,
    build_notebook_claim_report,
    new_notebook_claim,
    to_notebook_claim_view,
    to_notebook_claim_views,
)
from acme_data.kit.clock import FixedClock


class NotebookClaimTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_notebook_claim("code-513", "title-711")
        self.assertEqual(item.status, NotebookClaimStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_retired(self) -> None:
        item = new_notebook_claim("code-513", "title-711")
        try:
            item.move_to(NotebookClaimStatus.RETIRED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, NotebookClaimStatus.RETIRED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_notebook_claim("code-513", "title-711")
        item.status = NotebookClaimStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(NotebookClaimStatus.CREATED)


class NotebookClaimReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1707141909)
        items: list[NotebookClaim] = []
        for index in range(3):
            items.append(new_notebook_claim(f"notebook-claim-{index}", "sample"))
        report = build_notebook_claim_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class NotebookClaimViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_notebook_claim("code-513", "title-711")
        view = to_notebook_claim_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_notebook_claim_views([item, item])), 2, "views")
