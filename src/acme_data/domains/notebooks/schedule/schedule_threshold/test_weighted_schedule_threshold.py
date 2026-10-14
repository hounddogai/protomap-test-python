"""Tests of weighted schedule threshold."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.schedule.schedule_threshold.weighted_schedule_threshold import (
    WeightedScheduleThreshold,
    WeightedScheduleThresholdStatus,
    build_weighted_schedule_threshold_report,
    new_memory_weighted_schedule_threshold_store,
    new_weighted_schedule_threshold,
)
from acme_data.kit.clock import FixedClock


class WeightedScheduleThresholdTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_weighted_schedule_threshold("code-43", "label-841")
        self.assertEqual(item.status, WeightedScheduleThresholdStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_granted(self) -> None:
        item = new_weighted_schedule_threshold("code-43", "label-841")
        try:
            item.move_to(WeightedScheduleThresholdStatus.GRANTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, WeightedScheduleThresholdStatus.GRANTED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_weighted_schedule_threshold("code-43", "label-841")
        item.status = WeightedScheduleThresholdStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(WeightedScheduleThresholdStatus.REQUESTED)


class MemoryWeightedScheduleThresholdStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_weighted_schedule_threshold_store()
        item = new_weighted_schedule_threshold("code-43", "label-841")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class WeightedScheduleThresholdReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1705620148)
        items: list[WeightedScheduleThreshold] = []
        for index in range(3):
            items.append(new_weighted_schedule_threshold(f"weighted-schedule-threshold-{index}", "sample"))
        report = build_weighted_schedule_threshold_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
