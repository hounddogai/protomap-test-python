"""Tests of manual throttle target."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.throttle.targets.manual_throttle_target import (
    ManualThrottleTargetStatus,
    default_manual_throttle_target_engine,
    new_manual_throttle_target,
    new_memory_manual_throttle_target_store,
    to_manual_throttle_target_view,
    to_manual_throttle_target_views,
)
from acme_data.kit.flags import new_registry


class ManualThrottleTargetTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_manual_throttle_target("code-436", "label-570")
        self.assertEqual(item.status, ManualThrottleTargetStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_ready(self) -> None:
        item = new_manual_throttle_target("code-436", "label-570")
        try:
            item.move_to(ManualThrottleTargetStatus.READY)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ManualThrottleTargetStatus.READY, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_manual_throttle_target("code-436", "label-570")
        item.status = ManualThrottleTargetStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(ManualThrottleTargetStatus.IDLE)


class MemoryManualThrottleTargetStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_manual_throttle_target_store()
        item = new_manual_throttle_target("code-436", "label-570")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ManualThrottleTargetEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_manual_throttle_target_engine(new_registry())
        item = new_manual_throttle_target("code-436", "label-570")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ManualThrottleTargetViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_manual_throttle_target("code-436", "label-570")
        view = to_manual_throttle_target_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_manual_throttle_target_views([item, item])), 2, "views")
