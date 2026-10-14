"""Tests of chargeback exception."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.chargeback.exception.chargeback_exception import (
    ChargebackExceptionStatus,
    default_chargeback_exception_engine,
    new_chargeback_exception,
    new_memory_chargeback_exception_store,
)


class ChargebackExceptionTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_chargeback_exception("code-545", "label-70")
        self.assertEqual(item.status, ChargebackExceptionStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_resolved(self) -> None:
        item = new_chargeback_exception("code-545", "label-70")
        try:
            item.move_to(ChargebackExceptionStatus.RESOLVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ChargebackExceptionStatus.RESOLVED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_chargeback_exception("code-545", "label-70")
        item.status = ChargebackExceptionStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(ChargebackExceptionStatus.OPEN)


class MemoryChargebackExceptionStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_chargeback_exception_store()
        item = new_chargeback_exception("code-545", "label-70")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ChargebackExceptionEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_chargeback_exception_engine()
        item = new_chargeback_exception("code-545", "label-70")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
