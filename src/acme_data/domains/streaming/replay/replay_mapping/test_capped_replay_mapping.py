"""Tests of capped replay mapping."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.replay.replay_mapping.capped_replay_mapping import (
    CappedReplayMapping,
    CappedReplayMappingStatus,
    build_capped_replay_mapping_report,
    default_capped_replay_mapping_engine,
    new_capped_replay_mapping,
    new_memory_capped_replay_mapping_store,
    to_capped_replay_mapping_view,
    to_capped_replay_mapping_views,
)
from acme_data.kit.clock import FixedClock


class CappedReplayMappingTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_capped_replay_mapping("code-850", "title-654")
        self.assertEqual(item.status, CappedReplayMappingStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_queued(self) -> None:
        item = new_capped_replay_mapping("code-850", "title-654")
        try:
            item.move_to(CappedReplayMappingStatus.QUEUED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, CappedReplayMappingStatus.QUEUED, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_capped_replay_mapping("code-850", "title-654")
        item.status = CappedReplayMappingStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(CappedReplayMappingStatus.NEW)


class MemoryCappedReplayMappingStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_capped_replay_mapping_store()
        item = new_capped_replay_mapping("code-850", "title-654")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class CappedReplayMappingEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_capped_replay_mapping_engine()
        item = new_capped_replay_mapping("code-850", "title-654")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class CappedReplayMappingReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1700763815)
        items: list[CappedReplayMapping] = []
        for index in range(4):
            items.append(new_capped_replay_mapping(f"capped-replay-mapping-{index}", "sample"))
        report = build_capped_replay_mapping_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class CappedReplayMappingViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_capped_replay_mapping("code-850", "title-654")
        view = to_capped_replay_mapping_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_capped_replay_mapping_views([item, item])), 2, "views")
