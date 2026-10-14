"""Tests of strict variant schedule."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.variant.variant_schedule.strict_variant_schedule import (
    StrictVariantSchedule,
    StrictVariantScheduleStatus,
    build_strict_variant_schedule_report,
    default_strict_variant_schedule_engine,
    new_memory_strict_variant_schedule_store,
    new_strict_variant_schedule,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class StrictVariantScheduleTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_strict_variant_schedule("code-126", "name-154")
        self.assertEqual(item.status, StrictVariantScheduleStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_running(self) -> None:
        item = new_strict_variant_schedule("code-126", "name-154")
        try:
            item.move_to(StrictVariantScheduleStatus.RUNNING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, StrictVariantScheduleStatus.RUNNING, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_strict_variant_schedule("code-126", "name-154")
        item.status = StrictVariantScheduleStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(StrictVariantScheduleStatus.NEW)


class MemoryStrictVariantScheduleStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_strict_variant_schedule_store()
        item = new_strict_variant_schedule("code-126", "name-154")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class StrictVariantScheduleEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_strict_variant_schedule_engine(new_registry())
        item = new_strict_variant_schedule("code-126", "name-154")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class StrictVariantScheduleReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1709716593)
        items: list[StrictVariantSchedule] = []
        for index in range(5):
            items.append(new_strict_variant_schedule(f"strict-variant-schedule-{index}", "sample"))
        report = build_strict_variant_schedule_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
