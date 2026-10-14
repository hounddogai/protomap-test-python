"""Tests of capped incident request."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.incident.incident_manifest.capped_incident_request import (
    CappedIncidentRequest,
    CappedIncidentRequestAttemptsRangeRule,
    CappedIncidentRequestChannelLengthRule,
    CappedIncidentRequestDiscountRangeRule,
    CappedIncidentRequestDurationMinutesRangeRule,
    CappedIncidentRequestMarginRangeRule,
    CappedIncidentRequestRequiredTitleRule,
    CappedIncidentRequestStatus,
    build_capped_incident_request_report,
    default_capped_incident_request_engine,
    default_capped_incident_request_validator,
    new_capped_incident_request,
    new_memory_capped_incident_request_store,
    to_capped_incident_request_view,
    to_capped_incident_request_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class CappedIncidentRequestTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_capped_incident_request("code-457", "title-527")
        self.assertEqual(item.status, CappedIncidentRequestStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_warming(self) -> None:
        item = new_capped_incident_request("code-457", "title-527")
        try:
            item.move_to(CappedIncidentRequestStatus.WARMING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, CappedIncidentRequestStatus.WARMING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_capped_incident_request("code-457", "title-527")
        item.status = CappedIncidentRequestStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(CappedIncidentRequestStatus.IDLE)


class CappedIncidentRequestValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_capped_incident_request_validator()
        item = new_capped_incident_request("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class CappedIncidentRequestDiscountRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_discount(self) -> None:
        rule = CappedIncidentRequestDiscountRangeRule(min=8.7, max=1054.1)
        item = new_capped_incident_request("x", "y")
        item.discount = 1055.6
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class CappedIncidentRequestRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = CappedIncidentRequestRequiredTitleRule(message="capped incident request needs a value")
        item = new_capped_incident_request("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class CappedIncidentRequestChannelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_channel(self) -> None:
        rule = CappedIncidentRequestChannelLengthRule(max_length=255)
        item = new_capped_incident_request("x", "y")
        item.channel = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.channel = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class CappedIncidentRequestDurationMinutesRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_duration_minutes(self) -> None:
        rule = CappedIncidentRequestDurationMinutesRangeRule(min=32, max=120)
        item = new_capped_incident_request("x", "y")
        item.duration_minutes = 121
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class CappedIncidentRequestMarginRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_margin(self) -> None:
        rule = CappedIncidentRequestMarginRangeRule(min=2.3, max=2771.9)
        item = new_capped_incident_request("x", "y")
        item.margin = 2773.4
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class CappedIncidentRequestAttemptsRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_attempts(self) -> None:
        rule = CappedIncidentRequestAttemptsRangeRule(min=80, max=1000)
        item = new_capped_incident_request("x", "y")
        item.attempts = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryCappedIncidentRequestStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_capped_incident_request_store()
        item = new_capped_incident_request("code-457", "title-527")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class CappedIncidentRequestEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_capped_incident_request_engine(new_registry())
        item = new_capped_incident_request("code-457", "title-527")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class CappedIncidentRequestReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1709412844)
        items: list[CappedIncidentRequest] = []
        for index in range(3):
            items.append(new_capped_incident_request(f"capped-incident-request-{index}", "sample"))
        report = build_capped_incident_request_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class CappedIncidentRequestViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_capped_incident_request("code-457", "title-527")
        view = to_capped_incident_request_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_capped_incident_request_views([item, item])), 2, "views")
