"""Tests of scheduled audit agreement."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.audit.agreement.scheduled_audit_agreement import (
    ScheduledAuditAgreementStatus,
    new_memory_scheduled_audit_agreement_store,
    new_scheduled_audit_agreement,
    to_scheduled_audit_agreement_view,
    to_scheduled_audit_agreement_views,
)


class ScheduledAuditAgreementTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_scheduled_audit_agreement("code-488", "name-864")
        self.assertEqual(item.status, ScheduledAuditAgreementStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_granted(self) -> None:
        item = new_scheduled_audit_agreement("code-488", "name-864")
        try:
            item.move_to(ScheduledAuditAgreementStatus.GRANTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ScheduledAuditAgreementStatus.GRANTED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_scheduled_audit_agreement("code-488", "name-864")
        item.status = ScheduledAuditAgreementStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(ScheduledAuditAgreementStatus.REQUESTED)


class MemoryScheduledAuditAgreementStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_scheduled_audit_agreement_store()
        item = new_scheduled_audit_agreement("code-488", "name-864")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ScheduledAuditAgreementViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_scheduled_audit_agreement("code-488", "name-864")
        view = to_scheduled_audit_agreement_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_scheduled_audit_agreement_views([item, item])), 2, "views")
