"""Tests of strict export quota."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.export_item.export_quota.strict_export_quota import (
    StrictExportQuotaStatus,
    new_strict_export_quota,
)


class StrictExportQuotaTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_strict_export_quota("code-294", "name-116")
        self.assertEqual(item.status, StrictExportQuotaStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_queued(self) -> None:
        item = new_strict_export_quota("code-294", "name-116")
        try:
            item.move_to(StrictExportQuotaStatus.QUEUED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, StrictExportQuotaStatus.QUEUED, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_strict_export_quota("code-294", "name-116")
        item.status = StrictExportQuotaStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(StrictExportQuotaStatus.NEW)
