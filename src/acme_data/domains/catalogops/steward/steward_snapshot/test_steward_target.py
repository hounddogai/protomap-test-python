"""Tests of steward target."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.steward.steward_snapshot.steward_target import (
    StewardTargetStatus,
    default_steward_target_engine,
    new_memory_steward_target_store,
    new_steward_target,
)
from acme_data.kit.flags import new_registry


class StewardTargetTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_steward_target("code-988", "name-445")
        self.assertEqual(item.status, StewardTargetStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_revoked(self) -> None:
        item = new_steward_target("code-988", "name-445")
        try:
            item.move_to(StewardTargetStatus.REVOKED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, StewardTargetStatus.REVOKED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_steward_target("code-988", "name-445")
        item.status = StewardTargetStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(StewardTargetStatus.REQUESTED)


class MemoryStewardTargetStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_steward_target_store()
        item = new_steward_target("code-988", "name-445")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class StewardTargetEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_steward_target_engine(new_registry())
        item = new_steward_target("code-988", "name-445")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
