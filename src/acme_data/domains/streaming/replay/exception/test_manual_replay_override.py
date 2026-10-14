"""Tests of manual replay override."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.replay.exception.manual_replay_override import (
    ManualReplayOverrideStatus,
    default_manual_replay_override_engine,
    new_manual_replay_override,
    new_memory_manual_replay_override_store,
)


class ManualReplayOverrideTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_manual_replay_override("code-671", "title-553")
        self.assertEqual(item.status, ManualReplayOverrideStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_granted(self) -> None:
        item = new_manual_replay_override("code-671", "title-553")
        try:
            item.move_to(ManualReplayOverrideStatus.GRANTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ManualReplayOverrideStatus.GRANTED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_manual_replay_override("code-671", "title-553")
        item.status = ManualReplayOverrideStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(ManualReplayOverrideStatus.REQUESTED)


class MemoryManualReplayOverrideStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_manual_replay_override_store()
        item = new_manual_replay_override("code-671", "title-553")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ManualReplayOverrideEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_manual_replay_override_engine()
        item = new_manual_replay_override("code-671", "title-553")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
