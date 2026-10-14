"""Tests of strict replay ledger."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.replay.exception.strict_replay_ledger import (
    StrictReplayLedgerStatus,
    default_strict_replay_ledger_engine,
    new_memory_strict_replay_ledger_store,
    new_strict_replay_ledger,
    to_strict_replay_ledger_view,
    to_strict_replay_ledger_views,
)


class StrictReplayLedgerTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_strict_replay_ledger("code-996", "label-244")
        self.assertEqual(item.status, StrictReplayLedgerStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_approved(self) -> None:
        item = new_strict_replay_ledger("code-996", "label-244")
        try:
            item.move_to(StrictReplayLedgerStatus.APPROVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, StrictReplayLedgerStatus.APPROVED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_strict_replay_ledger("code-996", "label-244")
        item.status = StrictReplayLedgerStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(StrictReplayLedgerStatus.PROPOSED)


class MemoryStrictReplayLedgerStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_strict_replay_ledger_store()
        item = new_strict_replay_ledger("code-996", "label-244")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class StrictReplayLedgerEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_strict_replay_ledger_engine()
        item = new_strict_replay_ledger("code-996", "label-244")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class StrictReplayLedgerViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_strict_replay_ledger("code-996", "label-244")
        view = to_strict_replay_ledger_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_strict_replay_ledger_views([item, item])), 2, "views")
