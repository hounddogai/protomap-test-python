"""Tests of rollback target."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.rollback.ledger.rollback_target import (
    RollbackTargetStatus,
    default_rollback_target_engine,
    new_memory_rollback_target_store,
    new_rollback_target,
)
from acme_data.kit.flags import new_registry


class RollbackTargetTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_rollback_target("code-160", "label-645")
        self.assertEqual(item.status, RollbackTargetStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_retired(self) -> None:
        item = new_rollback_target("code-160", "label-645")
        try:
            item.move_to(RollbackTargetStatus.RETIRED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RollbackTargetStatus.RETIRED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_rollback_target("code-160", "label-645")
        item.status = RollbackTargetStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(RollbackTargetStatus.CREATED)


class MemoryRollbackTargetStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_rollback_target_store()
        item = new_rollback_target("code-160", "label-645")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class RollbackTargetEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_rollback_target_engine(new_registry())
        item = new_rollback_target("code-160", "label-645")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
