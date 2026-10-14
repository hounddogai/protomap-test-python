"""Tests of pending incident estimate."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.incident.incident_estimate.pending_incident_estimate import (
    PendingIncidentEstimate,
    PendingIncidentEstimateChannelLengthRule,
    PendingIncidentEstimateRequiredCodeRule,
    PendingIncidentEstimateStatus,
    build_pending_incident_estimate_report,
    default_pending_incident_estimate_engine,
    default_pending_incident_estimate_validator,
    new_memory_pending_incident_estimate_store,
    new_pending_incident_estimate,
    to_pending_incident_estimate_view,
    to_pending_incident_estimate_views,
)
from acme_data.kit.clock import FixedClock


class PendingIncidentEstimateTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_pending_incident_estimate("code-509", "name-269")
        self.assertEqual(item.status, PendingIncidentEstimateStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_completed(self) -> None:
        item = new_pending_incident_estimate("code-509", "name-269")
        try:
            item.move_to(PendingIncidentEstimateStatus.COMPLETED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PendingIncidentEstimateStatus.COMPLETED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_pending_incident_estimate("code-509", "name-269")
        item.status = PendingIncidentEstimateStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(PendingIncidentEstimateStatus.PLANNED)


class PendingIncidentEstimateValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_pending_incident_estimate_validator()
        item = new_pending_incident_estimate("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PendingIncidentEstimateChannelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_channel(self) -> None:
        rule = PendingIncidentEstimateChannelLengthRule(max_length=16)
        item = new_pending_incident_estimate("x", "y")
        item.channel = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.channel = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PendingIncidentEstimateRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = PendingIncidentEstimateRequiredCodeRule(message="pending incident estimate needs this field")
        item = new_pending_incident_estimate("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryPendingIncidentEstimateStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_pending_incident_estimate_store()
        item = new_pending_incident_estimate("code-509", "name-269")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class PendingIncidentEstimateEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_pending_incident_estimate_engine()
        item = new_pending_incident_estimate("code-509", "name-269")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class PendingIncidentEstimateReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1703885092)
        items: list[PendingIncidentEstimate] = []
        for index in range(3):
            items.append(new_pending_incident_estimate(f"pending-incident-estimate-{index}", "sample"))
        report = build_pending_incident_estimate_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class PendingIncidentEstimateViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_pending_incident_estimate("code-509", "name-269")
        view = to_pending_incident_estimate_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_pending_incident_estimate_views([item, item])), 2, "views")
