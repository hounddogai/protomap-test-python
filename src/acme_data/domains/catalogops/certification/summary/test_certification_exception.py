"""Tests of certification exception."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.certification.summary.certification_exception import (
    CertificationExceptionStatus,
    default_certification_exception_engine,
    new_certification_exception,
    new_memory_certification_exception_store,
    to_certification_exception_view,
    to_certification_exception_views,
)
from acme_data.kit.flags import new_registry


class CertificationExceptionTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_certification_exception("code-313", "title-993")
        self.assertEqual(item.status, CertificationExceptionStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_resolved(self) -> None:
        item = new_certification_exception("code-313", "title-993")
        try:
            item.move_to(CertificationExceptionStatus.RESOLVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, CertificationExceptionStatus.RESOLVED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_certification_exception("code-313", "title-993")
        item.status = CertificationExceptionStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(CertificationExceptionStatus.OPEN)


class MemoryCertificationExceptionStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_certification_exception_store()
        item = new_certification_exception("code-313", "title-993")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class CertificationExceptionEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_certification_exception_engine(new_registry())
        item = new_certification_exception("code-313", "title-993")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class CertificationExceptionViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_certification_exception("code-313", "title-993")
        view = to_certification_exception_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_certification_exception_views([item, item])), 2, "views")
