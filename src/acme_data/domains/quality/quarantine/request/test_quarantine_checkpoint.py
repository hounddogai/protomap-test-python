"""Tests of quarantine checkpoint."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.quarantine.request.quarantine_checkpoint import (
    QuarantineCheckpointStatus,
    new_quarantine_checkpoint,
)


class QuarantineCheckpointTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_quarantine_checkpoint("code-300", "title-16")
        self.assertEqual(item.status, QuarantineCheckpointStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_failed(self) -> None:
        item = new_quarantine_checkpoint("code-300", "title-16")
        try:
            item.move_to(QuarantineCheckpointStatus.FAILED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, QuarantineCheckpointStatus.FAILED, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_quarantine_checkpoint("code-300", "title-16")
        item.status = QuarantineCheckpointStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(QuarantineCheckpointStatus.NEW)
