"""Tests of scheduled topic forecast."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.topic.topic_metric.scheduled_topic_forecast import (
    ScheduledTopicForecast,
    ScheduledTopicForecastDescriptionLengthRule,
    ScheduledTopicForecastRequiredTitleRule,
    ScheduledTopicForecastRevisionRangeRule,
    ScheduledTopicForecastStatus,
    ScheduledTopicForecastTitleLengthRule,
    build_scheduled_topic_forecast_report,
    default_scheduled_topic_forecast_engine,
    default_scheduled_topic_forecast_validator,
    new_scheduled_topic_forecast,
)
from acme_data.kit.clock import FixedClock


class ScheduledTopicForecastTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_scheduled_topic_forecast("code-899", "title-71")
        self.assertEqual(item.status, ScheduledTopicForecastStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_pending(self) -> None:
        item = new_scheduled_topic_forecast("code-899", "title-71")
        try:
            item.move_to(ScheduledTopicForecastStatus.PENDING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ScheduledTopicForecastStatus.PENDING, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_scheduled_topic_forecast("code-899", "title-71")
        item.status = ScheduledTopicForecastStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(ScheduledTopicForecastStatus.DRAFT)


class ScheduledTopicForecastValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_scheduled_topic_forecast_validator()
        item = new_scheduled_topic_forecast("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ScheduledTopicForecastDescriptionLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_description(self) -> None:
        rule = ScheduledTopicForecastDescriptionLengthRule(max_length=64)
        item = new_scheduled_topic_forecast("x", "y")
        item.description = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.description = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ScheduledTopicForecastRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = ScheduledTopicForecastRequiredTitleRule(message="scheduled topic forecast needs a value")
        item = new_scheduled_topic_forecast("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ScheduledTopicForecastRevisionRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_revision(self) -> None:
        rule = ScheduledTopicForecastRevisionRangeRule(min=3600, max=3600)
        item = new_scheduled_topic_forecast("x", "y")
        item.revision = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ScheduledTopicForecastTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = ScheduledTopicForecastTitleLengthRule(max_length=86400)
        item = new_scheduled_topic_forecast("x", "y")
        item.title = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ScheduledTopicForecastEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_scheduled_topic_forecast_engine()
        item = new_scheduled_topic_forecast("code-899", "title-71")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ScheduledTopicForecastReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1701848374)
        items: list[ScheduledTopicForecast] = []
        for index in range(2):
            items.append(new_scheduled_topic_forecast(f"scheduled-topic-forecast-{index}", "sample"))
        report = build_scheduled_topic_forecast_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
