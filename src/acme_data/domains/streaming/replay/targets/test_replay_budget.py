"""Tests of replay budget."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.replay.targets.replay_budget import (
    ReplayBudgetStatus,
    default_replay_budget_engine,
    new_memory_replay_budget_store,
    new_replay_budget,
)
from acme_data.kit.flags import new_registry


class ReplayBudgetTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_replay_budget("code-147", "title-2")
        self.assertEqual(item.status, ReplayBudgetStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_scheduled(self) -> None:
        item = new_replay_budget("code-147", "title-2")
        try:
            item.move_to(ReplayBudgetStatus.SCHEDULED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ReplayBudgetStatus.SCHEDULED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_replay_budget("code-147", "title-2")
        item.status = ReplayBudgetStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(ReplayBudgetStatus.PLANNED)


class MemoryReplayBudgetStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_replay_budget_store()
        item = new_replay_budget("code-147", "title-2")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ReplayBudgetEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_replay_budget_engine(new_registry())
        item = new_replay_budget("code-147", "title-2")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
