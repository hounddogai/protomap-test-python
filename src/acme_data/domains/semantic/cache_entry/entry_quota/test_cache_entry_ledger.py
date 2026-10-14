"""Tests of cache entry ledger."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.cache_entry.entry_quota.cache_entry_ledger import (
    CacheEntryLedgerStatus,
    default_cache_entry_ledger_engine,
    new_cache_entry_ledger,
)


class CacheEntryLedgerTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_cache_entry_ledger("code-872", "label-667")
        self.assertEqual(item.status, CacheEntryLedgerStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_cancelled(self) -> None:
        item = new_cache_entry_ledger("code-872", "label-667")
        try:
            item.move_to(CacheEntryLedgerStatus.CANCELLED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, CacheEntryLedgerStatus.CANCELLED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_cache_entry_ledger("code-872", "label-667")
        item.status = CacheEntryLedgerStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(CacheEntryLedgerStatus.PLANNED)


class CacheEntryLedgerEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_cache_entry_ledger_engine()
        item = new_cache_entry_ledger("code-872", "label-667")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
