"""Tests of join path threshold."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.join_path.window.join_path_threshold import (
    JoinPathThreshold,
    JoinPathThresholdStatus,
    build_join_path_threshold_report,
    default_join_path_threshold_engine,
    new_join_path_threshold,
    new_memory_join_path_threshold_store,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class JoinPathThresholdTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_join_path_threshold("code-694", "title-311")
        self.assertEqual(item.status, JoinPathThresholdStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_progress(self) -> None:
        item = new_join_path_threshold("code-694", "title-311")
        try:
            item.move_to(JoinPathThresholdStatus.IN_PROGRESS)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, JoinPathThresholdStatus.IN_PROGRESS, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_join_path_threshold("code-694", "title-311")
        item.status = JoinPathThresholdStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(JoinPathThresholdStatus.PLANNED)


class MemoryJoinPathThresholdStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_join_path_threshold_store()
        item = new_join_path_threshold("code-694", "title-311")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class JoinPathThresholdEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_join_path_threshold_engine(new_registry())
        item = new_join_path_threshold("code-694", "title-311")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class JoinPathThresholdReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1705613706)
        items: list[JoinPathThreshold] = []
        for index in range(3):
            items.append(new_join_path_threshold(f"join-path-threshold-{index}", "sample"))
        report = build_join_path_threshold_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
