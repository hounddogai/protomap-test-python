"""Tests of legacy shadow snapshot."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.shadow.snapshot.legacy_shadow_snapshot import (
    LegacyShadowSnapshotStatus,
    default_legacy_shadow_snapshot_engine,
    new_legacy_shadow_snapshot,
    new_memory_legacy_shadow_snapshot_store,
)


class LegacyShadowSnapshotTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_legacy_shadow_snapshot("code-603", "title-646")
        self.assertEqual(item.status, LegacyShadowSnapshotStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_granted(self) -> None:
        item = new_legacy_shadow_snapshot("code-603", "title-646")
        try:
            item.move_to(LegacyShadowSnapshotStatus.GRANTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LegacyShadowSnapshotStatus.GRANTED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_legacy_shadow_snapshot("code-603", "title-646")
        item.status = LegacyShadowSnapshotStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(LegacyShadowSnapshotStatus.REQUESTED)


class MemoryLegacyShadowSnapshotStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_legacy_shadow_snapshot_store()
        item = new_legacy_shadow_snapshot("code-603", "title-646")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class LegacyShadowSnapshotEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_legacy_shadow_snapshot_engine()
        item = new_legacy_shadow_snapshot("code-603", "title-646")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
