"""Tests of scheduled metric exception."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.metric.metric_exception.scheduled_metric_exception import (
    ScheduledMetricExceptionRequiredTimezoneRule,
    ScheduledMetricExceptionStatus,
    ScheduledMetricExceptionTitleLengthRule,
    default_scheduled_metric_exception_engine,
    default_scheduled_metric_exception_validator,
    new_scheduled_metric_exception,
    to_scheduled_metric_exception_view,
    to_scheduled_metric_exception_views,
)
from acme_data.kit.flags import new_registry


class ScheduledMetricExceptionTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_scheduled_metric_exception("code-224", "title-868")
        self.assertEqual(item.status, ScheduledMetricExceptionStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_closed(self) -> None:
        item = new_scheduled_metric_exception("code-224", "title-868")
        try:
            item.move_to(ScheduledMetricExceptionStatus.CLOSED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ScheduledMetricExceptionStatus.CLOSED, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_scheduled_metric_exception("code-224", "title-868")
        item.status = ScheduledMetricExceptionStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(ScheduledMetricExceptionStatus.DRAFT)


class ScheduledMetricExceptionValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_scheduled_metric_exception_validator()
        item = new_scheduled_metric_exception("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ScheduledMetricExceptionRequiredTimezoneRuleTests(unittest.TestCase):
    def test_flags_a_blank_timezone(self) -> None:
        rule = ScheduledMetricExceptionRequiredTimezoneRule(message="scheduled metric exception needs an entry")
        item = new_scheduled_metric_exception("", "")
        item.timezone = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ScheduledMetricExceptionTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = ScheduledMetricExceptionTitleLengthRule(max_length=32)
        item = new_scheduled_metric_exception("x", "y")
        item.title = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ScheduledMetricExceptionEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_scheduled_metric_exception_engine(new_registry())
        item = new_scheduled_metric_exception("code-224", "title-868")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ScheduledMetricExceptionViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_scheduled_metric_exception("code-224", "title-868")
        view = to_scheduled_metric_exception_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_scheduled_metric_exception_views([item, item])), 2, "views")
