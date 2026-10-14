"""Tests of regional classification audit."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.classification.audit.regional_classification_audit import (
    RegionalClassificationAuditStatus,
    new_memory_regional_classification_audit_store,
    new_regional_classification_audit,
    to_regional_classification_audit_view,
    to_regional_classification_audit_views,
)


class RegionalClassificationAuditTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_regional_classification_audit("code-662", "name-227")
        self.assertEqual(item.status, RegionalClassificationAuditStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_resolved(self) -> None:
        item = new_regional_classification_audit("code-662", "name-227")
        try:
            item.move_to(RegionalClassificationAuditStatus.RESOLVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RegionalClassificationAuditStatus.RESOLVED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_regional_classification_audit("code-662", "name-227")
        item.status = RegionalClassificationAuditStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(RegionalClassificationAuditStatus.OPEN)


class MemoryRegionalClassificationAuditStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_regional_classification_audit_store()
        item = new_regional_classification_audit("code-662", "name-227")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class RegionalClassificationAuditViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_regional_classification_audit("code-662", "name-227")
        view = to_regional_classification_audit_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_regional_classification_audit_views([item, item])), 2, "views")
