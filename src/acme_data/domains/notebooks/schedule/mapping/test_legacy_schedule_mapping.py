"""Tests of legacy schedule mapping."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.schedule.mapping.legacy_schedule_mapping import (
    LegacyScheduleMapping,
    LegacyScheduleMappingStatus,
    build_legacy_schedule_mapping_report,
    new_legacy_schedule_mapping,
    new_memory_legacy_schedule_mapping_store,
)
from acme_data.kit.clock import FixedClock


class LegacyScheduleMappingTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_legacy_schedule_mapping("code-86", "name-390")
        self.assertEqual(item.status, LegacyScheduleMappingStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_draining(self) -> None:
        item = new_legacy_schedule_mapping("code-86", "name-390")
        try:
            item.move_to(LegacyScheduleMappingStatus.DRAINING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LegacyScheduleMappingStatus.DRAINING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_legacy_schedule_mapping("code-86", "name-390")
        item.status = LegacyScheduleMappingStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(LegacyScheduleMappingStatus.IDLE)


class MemoryLegacyScheduleMappingStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_legacy_schedule_mapping_store()
        item = new_legacy_schedule_mapping("code-86", "name-390")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class LegacyScheduleMappingReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1709857425)
        items: list[LegacyScheduleMapping] = []
        for index in range(2):
            items.append(new_legacy_schedule_mapping(f"legacy-schedule-mapping-{index}", "sample"))
        report = build_legacy_schedule_mapping_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
