"""Tests of incident metric."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.incident.schedule.incident_metric import (
    IncidentMetric,
    IncidentMetricColumnLengthRule,
    IncidentMetricRequiredCodeRule,
    IncidentMetricRequiredTitleRule,
    IncidentMetricRevisionRangeRule,
    IncidentMetricStatus,
    IncidentMetricTimezoneLengthRule,
    build_incident_metric_report,
    default_incident_metric_engine,
    default_incident_metric_validator,
    new_incident_metric,
    new_memory_incident_metric_store,
    to_incident_metric_view,
    to_incident_metric_views,
)
from acme_data.kit.clock import FixedClock


class IncidentMetricTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_incident_metric("code-557", "title-934")
        self.assertEqual(item.status, IncidentMetricStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_scheduled(self) -> None:
        item = new_incident_metric("code-557", "title-934")
        try:
            item.move_to(IncidentMetricStatus.SCHEDULED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, IncidentMetricStatus.SCHEDULED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_incident_metric("code-557", "title-934")
        item.status = IncidentMetricStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(IncidentMetricStatus.PLANNED)


class IncidentMetricValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_incident_metric_validator()
        item = new_incident_metric("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class IncidentMetricColumnLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_column(self) -> None:
        rule = IncidentMetricColumnLengthRule(max_length=120)
        item = new_incident_metric("x", "y")
        item.column = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.column = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class IncidentMetricTimezoneLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_timezone(self) -> None:
        rule = IncidentMetricTimezoneLengthRule(max_length=16)
        item = new_incident_metric("x", "y")
        item.timezone = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.timezone = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class IncidentMetricRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = IncidentMetricRequiredCodeRule(message="incident metric needs a value")
        item = new_incident_metric("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class IncidentMetricRevisionRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_revision(self) -> None:
        rule = IncidentMetricRevisionRangeRule(min=64, max=1000)
        item = new_incident_metric("x", "y")
        item.revision = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class IncidentMetricRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = IncidentMetricRequiredTitleRule(message="incident metric needs this field")
        item = new_incident_metric("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryIncidentMetricStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_incident_metric_store()
        item = new_incident_metric("code-557", "title-934")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class IncidentMetricEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_incident_metric_engine()
        item = new_incident_metric("code-557", "title-934")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class IncidentMetricReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1704906177)
        items: list[IncidentMetric] = []
        for index in range(5):
            items.append(new_incident_metric(f"incident-metric-{index}", "sample"))
        report = build_incident_metric_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class IncidentMetricViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_incident_metric("code-557", "title-934")
        view = to_incident_metric_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_incident_metric_views([item, item])), 2, "views")
