"""Tests of retention reservation."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.retention.retention_tier.retention_reservation import (
    RetentionReservationStatus,
    new_memory_retention_reservation_store,
    new_retention_reservation,
)


class RetentionReservationTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_retention_reservation("code-369", "name-37")
        self.assertEqual(item.status, RetentionReservationStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_resolved(self) -> None:
        item = new_retention_reservation("code-369", "name-37")
        try:
            item.move_to(RetentionReservationStatus.RESOLVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RetentionReservationStatus.RESOLVED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_retention_reservation("code-369", "name-37")
        item.status = RetentionReservationStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(RetentionReservationStatus.OPEN)


class MemoryRetentionReservationStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_retention_reservation_store()
        item = new_retention_reservation("code-369", "name-37")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")
