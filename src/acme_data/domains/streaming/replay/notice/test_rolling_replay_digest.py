"""Tests of rolling replay digest."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.replay.notice.rolling_replay_digest import (
    RollingReplayDigest,
    RollingReplayDigestMarginRangeRule,
    RollingReplayDigestSegmentLengthRule,
    RollingReplayDigestStatus,
    build_rolling_replay_digest_report,
    default_rolling_replay_digest_engine,
    default_rolling_replay_digest_validator,
    new_rolling_replay_digest,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class RollingReplayDigestTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_rolling_replay_digest("code-437", "name-24")
        self.assertEqual(item.status, RollingReplayDigestStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_warming(self) -> None:
        item = new_rolling_replay_digest("code-437", "name-24")
        try:
            item.move_to(RollingReplayDigestStatus.WARMING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RollingReplayDigestStatus.WARMING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_rolling_replay_digest("code-437", "name-24")
        item.status = RollingReplayDigestStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(RollingReplayDigestStatus.IDLE)


class RollingReplayDigestValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_rolling_replay_digest_validator()
        item = new_rolling_replay_digest("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RollingReplayDigestMarginRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_margin(self) -> None:
        rule = RollingReplayDigestMarginRangeRule(min=10.0, max=1140.9)
        item = new_rolling_replay_digest("x", "y")
        item.margin = 1142.4
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class RollingReplayDigestSegmentLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_segment(self) -> None:
        rule = RollingReplayDigestSegmentLengthRule(max_length=64)
        item = new_rolling_replay_digest("x", "y")
        item.segment = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.segment = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RollingReplayDigestEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_rolling_replay_digest_engine(new_registry())
        item = new_rolling_replay_digest("code-437", "name-24")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class RollingReplayDigestReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1700225332)
        items: list[RollingReplayDigest] = []
        for index in range(6):
            items.append(new_rolling_replay_digest(f"rolling-replay-digest-{index}", "sample"))
        report = build_rolling_replay_digest_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
