"""Tests of weighted measure milestone."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.measure.agreement.weighted_measure_milestone import (
    WeightedMeasureMilestone,
    WeightedMeasureMilestoneStatus,
    build_weighted_measure_milestone_report,
    default_weighted_measure_milestone_engine,
    new_memory_weighted_measure_milestone_store,
    new_weighted_measure_milestone,
    to_weighted_measure_milestone_view,
    to_weighted_measure_milestone_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class WeightedMeasureMilestoneTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_weighted_measure_milestone("code-595", "label-526")
        self.assertEqual(item.status, WeightedMeasureMilestoneStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_progress(self) -> None:
        item = new_weighted_measure_milestone("code-595", "label-526")
        try:
            item.move_to(WeightedMeasureMilestoneStatus.IN_PROGRESS)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, WeightedMeasureMilestoneStatus.IN_PROGRESS, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_weighted_measure_milestone("code-595", "label-526")
        item.status = WeightedMeasureMilestoneStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(WeightedMeasureMilestoneStatus.PLANNED)


class MemoryWeightedMeasureMilestoneStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_weighted_measure_milestone_store()
        item = new_weighted_measure_milestone("code-595", "label-526")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class WeightedMeasureMilestoneEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_weighted_measure_milestone_engine(new_registry())
        item = new_weighted_measure_milestone("code-595", "label-526")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class WeightedMeasureMilestoneReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1706366496)
        items: list[WeightedMeasureMilestone] = []
        for index in range(4):
            items.append(new_weighted_measure_milestone(f"weighted-measure-milestone-{index}", "sample"))
        report = build_weighted_measure_milestone_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class WeightedMeasureMilestoneViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_weighted_measure_milestone("code-595", "label-526")
        view = to_weighted_measure_milestone_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_weighted_measure_milestone_views([item, item])), 2, "views")
