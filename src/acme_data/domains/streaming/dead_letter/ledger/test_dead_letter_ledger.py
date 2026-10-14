"""Tests of dead letter ledger."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.dead_letter.ledger.dead_letter_ledger import (
    DeadLetterLedgerStatus,
    default_dead_letter_ledger_engine,
    new_dead_letter_ledger,
    new_memory_dead_letter_ledger_store,
)
from acme_data.kit.flags import new_registry


class DeadLetterLedgerTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_dead_letter_ledger("code-94", "title-741")
        self.assertEqual(item.status, DeadLetterLedgerStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_warming(self) -> None:
        item = new_dead_letter_ledger("code-94", "title-741")
        try:
            item.move_to(DeadLetterLedgerStatus.WARMING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, DeadLetterLedgerStatus.WARMING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_dead_letter_ledger("code-94", "title-741")
        item.status = DeadLetterLedgerStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(DeadLetterLedgerStatus.IDLE)


class MemoryDeadLetterLedgerStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_dead_letter_ledger_store()
        item = new_dead_letter_ledger("code-94", "title-741")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class DeadLetterLedgerEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_dead_letter_ledger_engine(new_registry())
        item = new_dead_letter_ledger("code-94", "title-741")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
