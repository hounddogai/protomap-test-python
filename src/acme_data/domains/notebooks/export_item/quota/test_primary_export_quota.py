"""Tests of primary export quota."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.export_item.quota.primary_export_quota import (
    PrimaryExportQuotaStatus,
    new_memory_primary_export_quota_store,
    new_primary_export_quota,
    to_primary_export_quota_view,
    to_primary_export_quota_views,
)


class PrimaryExportQuotaTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_primary_export_quota("code-778", "name-922")
        self.assertEqual(item.status, PrimaryExportQuotaStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_closed(self) -> None:
        item = new_primary_export_quota("code-778", "name-922")
        try:
            item.move_to(PrimaryExportQuotaStatus.CLOSED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PrimaryExportQuotaStatus.CLOSED, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_primary_export_quota("code-778", "name-922")
        item.status = PrimaryExportQuotaStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(PrimaryExportQuotaStatus.DRAFT)


class MemoryPrimaryExportQuotaStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_primary_export_quota_store()
        item = new_primary_export_quota("code-778", "name-922")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class PrimaryExportQuotaViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_primary_export_quota("code-778", "name-922")
        view = to_primary_export_quota_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_primary_export_quota_views([item, item])), 2, "views")
