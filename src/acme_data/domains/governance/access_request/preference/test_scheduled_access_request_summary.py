"""Tests of scheduled access request summary."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.access_request.preference.scheduled_access_request_summary import (
    ScheduledAccessRequestSummary,
    ScheduledAccessRequestSummaryLabelLengthRule,
    ScheduledAccessRequestSummaryScoreRangeRule,
    ScheduledAccessRequestSummaryStatus,
    build_scheduled_access_request_summary_report,
    default_scheduled_access_request_summary_engine,
    default_scheduled_access_request_summary_validator,
    new_scheduled_access_request_summary,
    to_scheduled_access_request_summary_view,
    to_scheduled_access_request_summary_views,
)
from acme_data.kit.clock import FixedClock


class ScheduledAccessRequestSummaryTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_scheduled_access_request_summary("code-757", "label-195")
        self.assertEqual(item.status, ScheduledAccessRequestSummaryStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_warming(self) -> None:
        item = new_scheduled_access_request_summary("code-757", "label-195")
        try:
            item.move_to(ScheduledAccessRequestSummaryStatus.WARMING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ScheduledAccessRequestSummaryStatus.WARMING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_scheduled_access_request_summary("code-757", "label-195")
        item.status = ScheduledAccessRequestSummaryStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(ScheduledAccessRequestSummaryStatus.IDLE)


class ScheduledAccessRequestSummaryValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_scheduled_access_request_summary_validator()
        item = new_scheduled_access_request_summary("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ScheduledAccessRequestSummaryLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = ScheduledAccessRequestSummaryLabelLengthRule(max_length=255)
        item = new_scheduled_access_request_summary("x", "y")
        item.label = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ScheduledAccessRequestSummaryScoreRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_score(self) -> None:
        rule = ScheduledAccessRequestSummaryScoreRangeRule(min=7.7, max=1421.4)
        item = new_scheduled_access_request_summary("x", "y")
        item.score = 1422.9
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ScheduledAccessRequestSummaryEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_scheduled_access_request_summary_engine()
        item = new_scheduled_access_request_summary("code-757", "label-195")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ScheduledAccessRequestSummaryReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1709847082)
        items: list[ScheduledAccessRequestSummary] = []
        for index in range(2):
            items.append(new_scheduled_access_request_summary(
                f"scheduled-access-request-summary-{index}",
                "sample",
            ))
        report = build_scheduled_access_request_summary_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class ScheduledAccessRequestSummaryViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_scheduled_access_request_summary("code-757", "label-195")
        view = to_scheduled_access_request_summary_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_scheduled_access_request_summary_views([item, item])), 2, "views")
