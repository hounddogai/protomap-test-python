"""Tests of snapshot assignment."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.snapshot.policy.snapshot_assignment import (
    SnapshotAssignmentStatus,
    new_snapshot_assignment,
)


class SnapshotAssignmentTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_snapshot_assignment("code-582", "name-729")
        self.assertEqual(item.status, SnapshotAssignmentStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_revoked(self) -> None:
        item = new_snapshot_assignment("code-582", "name-729")
        try:
            item.move_to(SnapshotAssignmentStatus.REVOKED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, SnapshotAssignmentStatus.REVOKED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_snapshot_assignment("code-582", "name-729")
        item.status = SnapshotAssignmentStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(SnapshotAssignmentStatus.REQUESTED)
