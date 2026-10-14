"""Tests of capped certification window."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.certification.certification_rollup.capped_certification_window import (
    CappedCertificationWindowStatus,
    default_capped_certification_window_engine,
    new_capped_certification_window,
    new_memory_capped_certification_window_store,
)
from acme_data.kit.flags import new_registry


class CappedCertificationWindowTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_capped_certification_window("code-261", "label-52")
        self.assertEqual(item.status, CappedCertificationWindowStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_completed(self) -> None:
        item = new_capped_certification_window("code-261", "label-52")
        try:
            item.move_to(CappedCertificationWindowStatus.COMPLETED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, CappedCertificationWindowStatus.COMPLETED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_capped_certification_window("code-261", "label-52")
        item.status = CappedCertificationWindowStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(CappedCertificationWindowStatus.PLANNED)


class MemoryCappedCertificationWindowStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_capped_certification_window_store()
        item = new_capped_certification_window("code-261", "label-52")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class CappedCertificationWindowEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_capped_certification_window_engine(new_registry())
        item = new_capped_certification_window("code-261", "label-52")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
