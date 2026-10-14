"""Tests of weighted replay exception."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.replay.rollup.weighted_replay_exception import (
    WeightedReplayException,
    WeightedReplayExceptionStatus,
    build_weighted_replay_exception_report,
    new_memory_weighted_replay_exception_store,
    new_weighted_replay_exception,
)
from acme_data.kit.clock import FixedClock


class WeightedReplayExceptionTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_weighted_replay_exception("code-411", "name-706")
        self.assertEqual(item.status, WeightedReplayExceptionStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_progress(self) -> None:
        item = new_weighted_replay_exception("code-411", "name-706")
        try:
            item.move_to(WeightedReplayExceptionStatus.IN_PROGRESS)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, WeightedReplayExceptionStatus.IN_PROGRESS, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_weighted_replay_exception("code-411", "name-706")
        item.status = WeightedReplayExceptionStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(WeightedReplayExceptionStatus.PLANNED)


class MemoryWeightedReplayExceptionStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_weighted_replay_exception_store()
        item = new_weighted_replay_exception("code-411", "name-706")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class WeightedReplayExceptionReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1703480414)
        items: list[WeightedReplayException] = []
        for index in range(4):
            items.append(new_weighted_replay_exception(f"weighted-replay-exception-{index}", "sample"))
        report = build_weighted_replay_exception_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
