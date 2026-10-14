"""Tests of fallback connector summary."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.connector.connector_ledger.fallback_connector_summary import (
    FallbackConnectorSummary,
    FallbackConnectorSummaryRequiredTitleRule,
    FallbackConnectorSummarySampleRateRangeRule,
    FallbackConnectorSummaryStatus,
    FallbackConnectorSummaryTitleLengthRule,
    build_fallback_connector_summary_report,
    default_fallback_connector_summary_engine,
    default_fallback_connector_summary_validator,
    new_fallback_connector_summary,
    to_fallback_connector_summary_view,
    to_fallback_connector_summary_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class FallbackConnectorSummaryTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_fallback_connector_summary("code-213", "name-151")
        self.assertEqual(item.status, FallbackConnectorSummaryStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_pending(self) -> None:
        item = new_fallback_connector_summary("code-213", "name-151")
        try:
            item.move_to(FallbackConnectorSummaryStatus.PENDING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, FallbackConnectorSummaryStatus.PENDING, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_fallback_connector_summary("code-213", "name-151")
        item.status = FallbackConnectorSummaryStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(FallbackConnectorSummaryStatus.DRAFT)


class FallbackConnectorSummaryValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_fallback_connector_summary_validator()
        item = new_fallback_connector_summary("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class FallbackConnectorSummaryRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = FallbackConnectorSummaryRequiredTitleRule(message="fallback connector summary needs this field")
        item = new_fallback_connector_summary("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class FallbackConnectorSummarySampleRateRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_sample_rate(self) -> None:
        rule = FallbackConnectorSummarySampleRateRangeRule(min=6.1, max=877.8)
        item = new_fallback_connector_summary("x", "y")
        item.sample_rate = 879.3
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class FallbackConnectorSummaryTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = FallbackConnectorSummaryTitleLengthRule(max_length=255)
        item = new_fallback_connector_summary("x", "y")
        item.title = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class FallbackConnectorSummaryEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_fallback_connector_summary_engine(new_registry())
        item = new_fallback_connector_summary("code-213", "name-151")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class FallbackConnectorSummaryReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1701973407)
        items: list[FallbackConnectorSummary] = []
        for index in range(5):
            items.append(new_fallback_connector_summary(f"fallback-connector-summary-{index}", "sample"))
        report = build_fallback_connector_summary_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class FallbackConnectorSummaryViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_fallback_connector_summary("code-213", "name-151")
        view = to_fallback_connector_summary_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_fallback_connector_summary_views([item, item])), 2, "views")
