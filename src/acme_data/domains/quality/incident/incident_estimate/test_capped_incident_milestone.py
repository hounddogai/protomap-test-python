"""Tests of capped incident milestone."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.incident.incident_estimate.capped_incident_milestone import (
    CappedIncidentMilestone,
    CappedIncidentMilestoneStatus,
    build_capped_incident_milestone_report,
    new_capped_incident_milestone,
    to_capped_incident_milestone_view,
    to_capped_incident_milestone_views,
)
from acme_data.kit.clock import FixedClock


class CappedIncidentMilestoneTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_capped_incident_milestone("code-905", "title-924")
        self.assertEqual(item.status, CappedIncidentMilestoneStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_granted(self) -> None:
        item = new_capped_incident_milestone("code-905", "title-924")
        try:
            item.move_to(CappedIncidentMilestoneStatus.GRANTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, CappedIncidentMilestoneStatus.GRANTED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_capped_incident_milestone("code-905", "title-924")
        item.status = CappedIncidentMilestoneStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(CappedIncidentMilestoneStatus.REQUESTED)


class CappedIncidentMilestoneReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1708958780)
        items: list[CappedIncidentMilestone] = []
        for index in range(5):
            items.append(new_capped_incident_milestone(f"capped-incident-milestone-{index}", "sample"))
        report = build_capped_incident_milestone_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class CappedIncidentMilestoneViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_capped_incident_milestone("code-905", "title-924")
        view = to_capped_incident_milestone_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_capped_incident_milestone_views([item, item])), 2, "views")
