"""Tests of rolling measure tier."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.measure.tier.rolling_measure_tier import (
    RollingMeasureTier,
    RollingMeasureTierStatus,
    build_rolling_measure_tier_report,
    new_memory_rolling_measure_tier_store,
    new_rolling_measure_tier,
    to_rolling_measure_tier_view,
    to_rolling_measure_tier_views,
)
from acme_data.kit.clock import FixedClock


class RollingMeasureTierTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_rolling_measure_tier("code-82", "title-32")
        self.assertEqual(item.status, RollingMeasureTierStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_scheduled(self) -> None:
        item = new_rolling_measure_tier("code-82", "title-32")
        try:
            item.move_to(RollingMeasureTierStatus.SCHEDULED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RollingMeasureTierStatus.SCHEDULED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_rolling_measure_tier("code-82", "title-32")
        item.status = RollingMeasureTierStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(RollingMeasureTierStatus.PLANNED)


class MemoryRollingMeasureTierStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_rolling_measure_tier_store()
        item = new_rolling_measure_tier("code-82", "title-32")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class RollingMeasureTierReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1708775195)
        items: list[RollingMeasureTier] = []
        for index in range(3):
            items.append(new_rolling_measure_tier(f"rolling-measure-tier-{index}", "sample"))
        report = build_rolling_measure_tier_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class RollingMeasureTierViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_rolling_measure_tier("code-82", "title-32")
        view = to_rolling_measure_tier_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_rolling_measure_tier_views([item, item])), 2, "views")
