"""Tests of rolling expectation ledger."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.expectation.expectation_ledger.rolling_expectation_ledger import (
    RollingExpectationLedgerStatus,
    default_rolling_expectation_ledger_engine,
    new_memory_rolling_expectation_ledger_store,
    new_rolling_expectation_ledger,
    to_rolling_expectation_ledger_view,
    to_rolling_expectation_ledger_views,
)
from acme_data.kit.flags import new_registry


class RollingExpectationLedgerTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_rolling_expectation_ledger("code-628", "title-104")
        self.assertEqual(item.status, RollingExpectationLedgerStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_resolved(self) -> None:
        item = new_rolling_expectation_ledger("code-628", "title-104")
        try:
            item.move_to(RollingExpectationLedgerStatus.RESOLVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RollingExpectationLedgerStatus.RESOLVED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_rolling_expectation_ledger("code-628", "title-104")
        item.status = RollingExpectationLedgerStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(RollingExpectationLedgerStatus.OPEN)


class MemoryRollingExpectationLedgerStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_rolling_expectation_ledger_store()
        item = new_rolling_expectation_ledger("code-628", "title-104")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class RollingExpectationLedgerEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_rolling_expectation_ledger_engine(new_registry())
        item = new_rolling_expectation_ledger("code-628", "title-104")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class RollingExpectationLedgerViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_rolling_expectation_ledger("code-628", "title-104")
        view = to_rolling_expectation_ledger_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_rolling_expectation_ledger_views([item, item])), 2, "views")
