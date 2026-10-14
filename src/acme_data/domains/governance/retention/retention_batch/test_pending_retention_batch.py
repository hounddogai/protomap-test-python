"""Tests of pending retention batch."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.retention.retention_batch.pending_retention_batch import (
    PendingRetentionBatchStatus,
    new_pending_retention_batch,
    to_pending_retention_batch_view,
    to_pending_retention_batch_views,
)


class PendingRetentionBatchTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_pending_retention_batch("code-122", "label-152")
        self.assertEqual(item.status, PendingRetentionBatchStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_pending(self) -> None:
        item = new_pending_retention_batch("code-122", "label-152")
        try:
            item.move_to(PendingRetentionBatchStatus.PENDING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PendingRetentionBatchStatus.PENDING, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_pending_retention_batch("code-122", "label-152")
        item.status = PendingRetentionBatchStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(PendingRetentionBatchStatus.DRAFT)


class PendingRetentionBatchViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_pending_retention_batch("code-122", "label-152")
        view = to_pending_retention_batch_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_pending_retention_batch_views([item, item])), 2, "views")
