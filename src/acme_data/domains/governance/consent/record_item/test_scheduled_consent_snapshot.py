"""Tests of scheduled consent snapshot."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.consent.record_item.scheduled_consent_snapshot import (
    ScheduledConsentSnapshotStatus,
    new_memory_scheduled_consent_snapshot_store,
    new_scheduled_consent_snapshot,
)


class ScheduledConsentSnapshotTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_scheduled_consent_snapshot("code-36", "name-326")
        self.assertEqual(item.status, ScheduledConsentSnapshotStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_rejected(self) -> None:
        item = new_scheduled_consent_snapshot("code-36", "name-326")
        try:
            item.move_to(ScheduledConsentSnapshotStatus.REJECTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ScheduledConsentSnapshotStatus.REJECTED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_scheduled_consent_snapshot("code-36", "name-326")
        item.status = ScheduledConsentSnapshotStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(ScheduledConsentSnapshotStatus.PROPOSED)


class MemoryScheduledConsentSnapshotStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_scheduled_consent_snapshot_store()
        item = new_scheduled_consent_snapshot("code-36", "name-326")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")
