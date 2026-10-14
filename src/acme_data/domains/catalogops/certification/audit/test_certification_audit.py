"""Tests of certification audit."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.certification.audit.certification_audit import (
    CertificationAuditStatus,
    default_certification_audit_engine,
    new_certification_audit,
    new_memory_certification_audit_store,
)
from acme_data.kit.flags import new_registry


class CertificationAuditTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_certification_audit("code-133", "title-321")
        self.assertEqual(item.status, CertificationAuditStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_reopened(self) -> None:
        item = new_certification_audit("code-133", "title-321")
        try:
            item.move_to(CertificationAuditStatus.REOPENED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, CertificationAuditStatus.REOPENED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_certification_audit("code-133", "title-321")
        item.status = CertificationAuditStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(CertificationAuditStatus.OPEN)


class MemoryCertificationAuditStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_certification_audit_store()
        item = new_certification_audit("code-133", "title-321")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class CertificationAuditEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_certification_audit_engine(new_registry())
        item = new_certification_audit("code-133", "title-321")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
