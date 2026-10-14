"""Tests of lenient incident schedule."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.incident.estimate.lenient_incident_schedule import (
    LenientIncidentSchedule,
    LenientIncidentScheduleStatus,
    build_lenient_incident_schedule_report,
    new_lenient_incident_schedule,
    new_memory_lenient_incident_schedule_store,
)
from acme_data.kit.clock import FixedClock


class LenientIncidentScheduleTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_lenient_incident_schedule("code-493", "title-926")
        self.assertEqual(item.status, LenientIncidentScheduleStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_validated(self) -> None:
        item = new_lenient_incident_schedule("code-493", "title-926")
        try:
            item.move_to(LenientIncidentScheduleStatus.VALIDATED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LenientIncidentScheduleStatus.VALIDATED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_lenient_incident_schedule("code-493", "title-926")
        item.status = LenientIncidentScheduleStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(LenientIncidentScheduleStatus.CREATED)


class MemoryLenientIncidentScheduleStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_lenient_incident_schedule_store()
        item = new_lenient_incident_schedule("code-493", "title-926")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class LenientIncidentScheduleReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1708846624)
        items: list[LenientIncidentSchedule] = []
        for index in range(2):
            items.append(new_lenient_incident_schedule(f"lenient-incident-schedule-{index}", "sample"))
        report = build_lenient_incident_schedule_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
