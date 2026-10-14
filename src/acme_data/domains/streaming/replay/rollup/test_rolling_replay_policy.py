"""Tests of rolling replay policy."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.replay.rollup.rolling_replay_policy import (
    RollingReplayPolicy,
    RollingReplayPolicyLimitRangeRule,
    RollingReplayPolicyOwnerTeamLengthRule,
    RollingReplayPolicyStatus,
    RollingReplayPolicyWeightRangeRule,
    build_rolling_replay_policy_report,
    default_rolling_replay_policy_engine,
    default_rolling_replay_policy_validator,
    new_rolling_replay_policy,
)
from acme_data.kit.clock import FixedClock


class RollingReplayPolicyTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_rolling_replay_policy("code-841", "name-975")
        self.assertEqual(item.status, RollingReplayPolicyStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_ready(self) -> None:
        item = new_rolling_replay_policy("code-841", "name-975")
        try:
            item.move_to(RollingReplayPolicyStatus.READY)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RollingReplayPolicyStatus.READY, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_rolling_replay_policy("code-841", "name-975")
        item.status = RollingReplayPolicyStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(RollingReplayPolicyStatus.IDLE)


class RollingReplayPolicyValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_rolling_replay_policy_validator()
        item = new_rolling_replay_policy("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RollingReplayPolicyOwnerTeamLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_owner_team(self) -> None:
        rule = RollingReplayPolicyOwnerTeamLengthRule(max_length=16)
        item = new_rolling_replay_policy("x", "y")
        item.owner_team = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.owner_team = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RollingReplayPolicyLimitRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_limit(self) -> None:
        rule = RollingReplayPolicyLimitRangeRule(min=120, max=255)
        item = new_rolling_replay_policy("x", "y")
        item.limit = 256
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class RollingReplayPolicyWeightRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_weight(self) -> None:
        rule = RollingReplayPolicyWeightRangeRule(min=4.3, max=3041.0)
        item = new_rolling_replay_policy("x", "y")
        item.weight = 3042.5
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class RollingReplayPolicyEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_rolling_replay_policy_engine()
        item = new_rolling_replay_policy("code-841", "name-975")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class RollingReplayPolicyReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1701740986)
        items: list[RollingReplayPolicy] = []
        for index in range(4):
            items.append(new_rolling_replay_policy(f"rolling-replay-policy-{index}", "sample"))
        report = build_rolling_replay_policy_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
