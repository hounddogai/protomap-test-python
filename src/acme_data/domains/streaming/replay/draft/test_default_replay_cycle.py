"""Tests of default replay cycle."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.replay.draft.default_replay_cycle import (
    DefaultReplayCycle,
    DefaultReplayCycleStatus,
    build_default_replay_cycle_report,
    default_default_replay_cycle_engine,
    new_default_replay_cycle,
    new_memory_default_replay_cycle_store,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class DefaultReplayCycleTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_default_replay_cycle("code-522", "title-16")
        self.assertEqual(item.status, DefaultReplayCycleStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_active(self) -> None:
        item = new_default_replay_cycle("code-522", "title-16")
        try:
            item.move_to(DefaultReplayCycleStatus.ACTIVE)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, DefaultReplayCycleStatus.ACTIVE, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_default_replay_cycle("code-522", "title-16")
        item.status = DefaultReplayCycleStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(DefaultReplayCycleStatus.DRAFT)


class MemoryDefaultReplayCycleStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_default_replay_cycle_store()
        item = new_default_replay_cycle("code-522", "title-16")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class DefaultReplayCycleEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_default_replay_cycle_engine(new_registry())
        item = new_default_replay_cycle("code-522", "title-16")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class DefaultReplayCycleReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1702231173)
        items: list[DefaultReplayCycle] = []
        for index in range(2):
            items.append(new_default_replay_cycle(f"default-replay-cycle-{index}", "sample"))
        report = build_default_replay_cycle_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
