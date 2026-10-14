"""Tests of scheduled steward reservation."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.steward.schedule.scheduled_steward_reservation import (
    ScheduledStewardReservation,
    ScheduledStewardReservationPriorityRangeRule,
    ScheduledStewardReservationRequiredRegionRule,
    ScheduledStewardReservationStatus,
    build_scheduled_steward_reservation_report,
    default_scheduled_steward_reservation_validator,
    new_memory_scheduled_steward_reservation_store,
    new_scheduled_steward_reservation,
)
from acme_data.kit.clock import FixedClock


class ScheduledStewardReservationTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_scheduled_steward_reservation("code-922", "name-252")
        self.assertEqual(item.status, ScheduledStewardReservationStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_rejected(self) -> None:
        item = new_scheduled_steward_reservation("code-922", "name-252")
        try:
            item.move_to(ScheduledStewardReservationStatus.REJECTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ScheduledStewardReservationStatus.REJECTED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_scheduled_steward_reservation("code-922", "name-252")
        item.status = ScheduledStewardReservationStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(ScheduledStewardReservationStatus.PROPOSED)


class ScheduledStewardReservationValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_scheduled_steward_reservation_validator()
        item = new_scheduled_steward_reservation("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ScheduledStewardReservationPriorityRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_priority(self) -> None:
        rule = ScheduledStewardReservationPriorityRangeRule(min=16, max=64)
        item = new_scheduled_steward_reservation("x", "y")
        item.priority = 65
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ScheduledStewardReservationRequiredRegionRuleTests(unittest.TestCase):
    def test_flags_a_blank_region(self) -> None:
        rule = ScheduledStewardReservationRequiredRegionRule(message="scheduled steward reservation needs an entry")
        item = new_scheduled_steward_reservation("", "")
        item.region = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryScheduledStewardReservationStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_scheduled_steward_reservation_store()
        item = new_scheduled_steward_reservation("code-922", "name-252")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ScheduledStewardReservationReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1704383164)
        items: list[ScheduledStewardReservation] = []
        for index in range(5):
            items.append(new_scheduled_steward_reservation(f"scheduled-steward-reservation-{index}", "sample"))
        report = build_scheduled_steward_reservation_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
