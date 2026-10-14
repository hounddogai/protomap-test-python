"""Tests of certification milestone."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.certification.notice.certification_milestone import (
    CertificationMilestoneStatus,
    default_certification_milestone_engine,
    new_certification_milestone,
    new_memory_certification_milestone_store,
)


class CertificationMilestoneTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_certification_milestone("code-342", "title-652")
        self.assertEqual(item.status, CertificationMilestoneStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_pending(self) -> None:
        item = new_certification_milestone("code-342", "title-652")
        try:
            item.move_to(CertificationMilestoneStatus.PENDING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, CertificationMilestoneStatus.PENDING, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_certification_milestone("code-342", "title-652")
        item.status = CertificationMilestoneStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(CertificationMilestoneStatus.DRAFT)


class MemoryCertificationMilestoneStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_certification_milestone_store()
        item = new_certification_milestone("code-342", "title-652")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class CertificationMilestoneEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_certification_milestone_engine()
        item = new_certification_milestone("code-342", "title-652")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
