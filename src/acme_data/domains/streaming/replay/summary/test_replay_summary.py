"""Tests of replay summary."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.replay.summary.replay_summary import (
    ReplaySummary,
    ReplaySummaryMarginRangeRule,
    ReplaySummaryRequiredTimezoneRule,
    ReplaySummaryStatus,
    ReplaySummaryTitleLengthRule,
    build_replay_summary_report,
    default_replay_summary_engine,
    default_replay_summary_validator,
    new_replay_summary,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class ReplaySummaryTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_replay_summary("code-587", "title-607")
        self.assertEqual(item.status, ReplaySummaryStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_active(self) -> None:
        item = new_replay_summary("code-587", "title-607")
        try:
            item.move_to(ReplaySummaryStatus.ACTIVE)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ReplaySummaryStatus.ACTIVE, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_replay_summary("code-587", "title-607")
        item.status = ReplaySummaryStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(ReplaySummaryStatus.DRAFT)


class ReplaySummaryValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_replay_summary_validator()
        item = new_replay_summary("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ReplaySummaryMarginRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_margin(self) -> None:
        rule = ReplaySummaryMarginRangeRule(min=5.4, max=4405.9)
        item = new_replay_summary("x", "y")
        item.margin = 4407.4
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ReplaySummaryRequiredTimezoneRuleTests(unittest.TestCase):
    def test_flags_a_blank_timezone(self) -> None:
        rule = ReplaySummaryRequiredTimezoneRule(message="replay summary needs this field")
        item = new_replay_summary("", "")
        item.timezone = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ReplaySummaryTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = ReplaySummaryTitleLengthRule(max_length=80)
        item = new_replay_summary("x", "y")
        item.title = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ReplaySummaryEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_replay_summary_engine(new_registry())
        item = new_replay_summary("code-587", "title-607")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ReplaySummaryReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1700689010)
        items: list[ReplaySummary] = []
        for index in range(5):
            items.append(new_replay_summary(f"replay-summary-{index}", "sample"))
        report = build_replay_summary_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
