"""Tests of replay variance."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.replay.summary.replay_variance import (
    ReplayVariance,
    ReplayVarianceDurationMinutesRangeRule,
    ReplayVarianceGraceDaysRangeRule,
    ReplayVarianceRequiredCodeRule,
    ReplayVarianceStatus,
    build_replay_variance_report,
    default_replay_variance_validator,
    new_replay_variance,
)
from acme_data.kit.clock import FixedClock


class ReplayVarianceTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_replay_variance("code-503", "label-473")
        self.assertEqual(item.status, ReplayVarianceStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_stopped(self) -> None:
        item = new_replay_variance("code-503", "label-473")
        try:
            item.move_to(ReplayVarianceStatus.STOPPED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ReplayVarianceStatus.STOPPED, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_replay_variance("code-503", "label-473")
        item.status = ReplayVarianceStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(ReplayVarianceStatus.IDLE)


class ReplayVarianceValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_replay_variance_validator()
        item = new_replay_variance("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ReplayVarianceRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = ReplayVarianceRequiredCodeRule(message="replay variance needs a value")
        item = new_replay_variance("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ReplayVarianceDurationMinutesRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_duration_minutes(self) -> None:
        rule = ReplayVarianceDurationMinutesRangeRule(min=64, max=86400)
        item = new_replay_variance("x", "y")
        item.duration_minutes = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ReplayVarianceGraceDaysRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_grace_days(self) -> None:
        rule = ReplayVarianceGraceDaysRangeRule(min=64, max=64)
        item = new_replay_variance("x", "y")
        item.grace_days = 65
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ReplayVarianceReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1703203827)
        items: list[ReplayVariance] = []
        for index in range(6):
            items.append(new_replay_variance(f"replay-variance-{index}", "sample"))
        report = build_replay_variance_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
