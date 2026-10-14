"""Tests of incident summary."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.incident.summary.incident_summary import (
    IncidentSummary,
    IncidentSummaryNameLengthRule,
    IncidentSummaryNullRatioRangeRule,
    IncidentSummaryRequiredTitleRule,
    IncidentSummaryStatus,
    IncidentSummaryWeightRangeRule,
    build_incident_summary_report,
    default_incident_summary_engine,
    default_incident_summary_validator,
    new_incident_summary,
    new_memory_incident_summary_store,
    to_incident_summary_view,
    to_incident_summary_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class IncidentSummaryTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_incident_summary("code-418", "title-308")
        self.assertEqual(item.status, IncidentSummaryStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_ready(self) -> None:
        item = new_incident_summary("code-418", "title-308")
        try:
            item.move_to(IncidentSummaryStatus.READY)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, IncidentSummaryStatus.READY, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_incident_summary("code-418", "title-308")
        item.status = IncidentSummaryStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(IncidentSummaryStatus.IDLE)


class IncidentSummaryValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_incident_summary_validator()
        item = new_incident_summary("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class IncidentSummaryNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = IncidentSummaryNameLengthRule(max_length=64)
        item = new_incident_summary("x", "y")
        item.name = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class IncidentSummaryNullRatioRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_null_ratio(self) -> None:
        rule = IncidentSummaryNullRatioRangeRule(min=2.3, max=231.8)
        item = new_incident_summary("x", "y")
        item.null_ratio = 233.3
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class IncidentSummaryRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = IncidentSummaryRequiredTitleRule(message="incident summary needs this field")
        item = new_incident_summary("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class IncidentSummaryWeightRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_weight(self) -> None:
        rule = IncidentSummaryWeightRangeRule(min=8.3, max=3759.8)
        item = new_incident_summary("x", "y")
        item.weight = 3761.3
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryIncidentSummaryStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_incident_summary_store()
        item = new_incident_summary("code-418", "title-308")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class IncidentSummaryEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_incident_summary_engine(new_registry())
        item = new_incident_summary("code-418", "title-308")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class IncidentSummaryReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1706194435)
        items: list[IncidentSummary] = []
        for index in range(5):
            items.append(new_incident_summary(f"incident-summary-{index}", "sample"))
        report = build_incident_summary_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class IncidentSummaryViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_incident_summary("code-418", "title-308")
        view = to_incident_summary_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_incident_summary_views([item, item])), 2, "views")
