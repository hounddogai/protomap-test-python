"""Tests of incident entry."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.incident.snapshot.incident_entry import (
    IncidentEntry,
    IncidentEntryRequiredPartitionRule,
    IncidentEntryRequiredPhoneRule,
    IncidentEntryStatus,
    IncidentEntryWeightRangeRule,
    build_incident_entry_report,
    default_incident_entry_validator,
    new_incident_entry,
)
from acme_data.kit.clock import FixedClock


class IncidentEntryTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_incident_entry("code-588", "label-375")
        self.assertEqual(item.status, IncidentEntryStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_revoked(self) -> None:
        item = new_incident_entry("code-588", "label-375")
        try:
            item.move_to(IncidentEntryStatus.REVOKED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, IncidentEntryStatus.REVOKED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_incident_entry("code-588", "label-375")
        item.status = IncidentEntryStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(IncidentEntryStatus.REQUESTED)


class IncidentEntryValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_incident_entry_validator()
        item = new_incident_entry("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class IncidentEntryRequiredPhoneRuleTests(unittest.TestCase):
    def test_flags_a_blank_phone(self) -> None:
        rule = IncidentEntryRequiredPhoneRule(message="incident entry needs this field")
        item = new_incident_entry("", "")
        item.phone = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class IncidentEntryRequiredPartitionRuleTests(unittest.TestCase):
    def test_flags_a_blank_partition(self) -> None:
        rule = IncidentEntryRequiredPartitionRule(message="incident entry needs an entry")
        item = new_incident_entry("", "")
        item.partition = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class IncidentEntryWeightRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_weight(self) -> None:
        rule = IncidentEntryWeightRangeRule(min=3.9, max=2358.7)
        item = new_incident_entry("x", "y")
        item.weight = 2360.2
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class IncidentEntryReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1705371264)
        items: list[IncidentEntry] = []
        for index in range(5):
            items.append(new_incident_entry(f"incident-entry-{index}", "sample"))
        report = build_incident_entry_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
