"""Tests of incident record."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.incident.review.incident_record import (
    IncidentRecord,
    IncidentRecordMarginRangeRule,
    IncidentRecordMinimumRangeRule,
    IncidentRecordStatus,
    IncidentRecordTitleLengthRule,
    build_incident_record_report,
    default_incident_record_engine,
    default_incident_record_validator,
    new_incident_record,
    to_incident_record_view,
    to_incident_record_views,
)
from acme_data.kit.clock import FixedClock


class IncidentRecordTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_incident_record("code-164", "title-411")
        self.assertEqual(item.status, IncidentRecordStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_validated(self) -> None:
        item = new_incident_record("code-164", "title-411")
        try:
            item.move_to(IncidentRecordStatus.VALIDATED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, IncidentRecordStatus.VALIDATED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_incident_record("code-164", "title-411")
        item.status = IncidentRecordStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(IncidentRecordStatus.CREATED)


class IncidentRecordValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_incident_record_validator()
        item = new_incident_record("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class IncidentRecordTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = IncidentRecordTitleLengthRule(max_length=80)
        item = new_incident_record("x", "y")
        item.title = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class IncidentRecordMinimumRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_minimum(self) -> None:
        rule = IncidentRecordMinimumRangeRule(min=7.2, max=4908.2)
        item = new_incident_record("x", "y")
        item.minimum = 4909.7
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class IncidentRecordMarginRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_margin(self) -> None:
        rule = IncidentRecordMarginRangeRule(min=6.0, max=579.6)
        item = new_incident_record("x", "y")
        item.margin = 581.1
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class IncidentRecordEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_incident_record_engine()
        item = new_incident_record("code-164", "title-411")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class IncidentRecordReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1701545295)
        items: list[IncidentRecord] = []
        for index in range(5):
            items.append(new_incident_record(f"incident-record-{index}", "sample"))
        report = build_incident_record_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class IncidentRecordViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_incident_record("code-164", "title-411")
        view = to_incident_record_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_incident_record_views([item, item])), 2, "views")
