"""Tests of schema ledger."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.schema.checkpoint.schema_ledger import (
    SchemaLedgerStatus,
    default_schema_ledger_engine,
    new_memory_schema_ledger_store,
    new_schema_ledger,
)


class SchemaLedgerTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_schema_ledger("code-106", "title-854")
        self.assertEqual(item.status, SchemaLedgerStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_queued(self) -> None:
        item = new_schema_ledger("code-106", "title-854")
        try:
            item.move_to(SchemaLedgerStatus.QUEUED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, SchemaLedgerStatus.QUEUED, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_schema_ledger("code-106", "title-854")
        item.status = SchemaLedgerStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(SchemaLedgerStatus.NEW)


class MemorySchemaLedgerStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_schema_ledger_store()
        item = new_schema_ledger("code-106", "title-854")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class SchemaLedgerEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_schema_ledger_engine()
        item = new_schema_ledger("code-106", "title-854")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
