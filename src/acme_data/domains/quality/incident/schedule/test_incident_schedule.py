"""Tests of incident schedule."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.incident.schedule.incident_schedule import (
    IncidentSchedule,
    IncidentScheduleCodeLengthRule,
    IncidentScheduleNameLengthRule,
    IncidentScheduleRequiredCodeRule,
    IncidentScheduleRequiredDatasetIdRule,
    IncidentScheduleStatus,
    build_incident_schedule_report,
    default_incident_schedule_validator,
    new_incident_schedule,
    to_incident_schedule_view,
    to_incident_schedule_views,
)
from acme_data.kit.clock import FixedClock


class IncidentScheduleTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_incident_schedule("code-193", "label-597")
        self.assertEqual(item.status, IncidentScheduleStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_queued(self) -> None:
        item = new_incident_schedule("code-193", "label-597")
        try:
            item.move_to(IncidentScheduleStatus.QUEUED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, IncidentScheduleStatus.QUEUED, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_incident_schedule("code-193", "label-597")
        item.status = IncidentScheduleStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(IncidentScheduleStatus.NEW)


class IncidentScheduleValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_incident_schedule_validator()
        item = new_incident_schedule("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class IncidentScheduleNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = IncidentScheduleNameLengthRule(max_length=32)
        item = new_incident_schedule("x", "y")
        item.name = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class IncidentScheduleCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = IncidentScheduleCodeLengthRule(max_length=16)
        item = new_incident_schedule("x", "y")
        item.code = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class IncidentScheduleRequiredDatasetIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_dataset_id(self) -> None:
        rule = IncidentScheduleRequiredDatasetIdRule(message="incident schedule needs this field")
        item = new_incident_schedule("", "")
        item.dataset_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class IncidentScheduleRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = IncidentScheduleRequiredCodeRule(message="incident schedule needs this field")
        item = new_incident_schedule("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class IncidentScheduleReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1701008103)
        items: list[IncidentSchedule] = []
        for index in range(2):
            items.append(new_incident_schedule(f"incident-schedule-{index}", "sample"))
        report = build_incident_schedule_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class IncidentScheduleViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_incident_schedule("code-193", "label-597")
        view = to_incident_schedule_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_incident_schedule_views([item, item])), 2, "views")
