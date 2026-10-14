"""Tests of manual domain snapshot."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.domain.snapshot.manual_domain_snapshot import (
    ManualDomainSnapshotStatus,
    new_manual_domain_snapshot,
    to_manual_domain_snapshot_view,
    to_manual_domain_snapshot_views,
)


class ManualDomainSnapshotTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_manual_domain_snapshot("code-356", "name-325")
        self.assertEqual(item.status, ManualDomainSnapshotStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_review(self) -> None:
        item = new_manual_domain_snapshot("code-356", "name-325")
        try:
            item.move_to(ManualDomainSnapshotStatus.IN_REVIEW)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ManualDomainSnapshotStatus.IN_REVIEW, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_manual_domain_snapshot("code-356", "name-325")
        item.status = ManualDomainSnapshotStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(ManualDomainSnapshotStatus.OPEN)


class ManualDomainSnapshotViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_manual_domain_snapshot("code-356", "name-325")
        view = to_manual_domain_snapshot_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_manual_domain_snapshot_views([item, item])), 2, "views")
