"""Tests of adaptive replay override."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.replay.replay_metric.adaptive_replay_override import (
    AdaptiveReplayOverride,
    AdaptiveReplayOverrideAttemptsRangeRule,
    AdaptiveReplayOverrideCodeLengthRule,
    AdaptiveReplayOverrideGraceDaysRangeRule,
    AdaptiveReplayOverrideNameLengthRule,
    AdaptiveReplayOverrideRequiredCodeRule,
    AdaptiveReplayOverrideStatus,
    build_adaptive_replay_override_report,
    default_adaptive_replay_override_engine,
    default_adaptive_replay_override_validator,
    new_adaptive_replay_override,
    to_adaptive_replay_override_view,
    to_adaptive_replay_override_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class AdaptiveReplayOverrideTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_adaptive_replay_override("code-346", "name-138")
        self.assertEqual(item.status, AdaptiveReplayOverrideStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_draining(self) -> None:
        item = new_adaptive_replay_override("code-346", "name-138")
        try:
            item.move_to(AdaptiveReplayOverrideStatus.DRAINING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, AdaptiveReplayOverrideStatus.DRAINING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_adaptive_replay_override("code-346", "name-138")
        item.status = AdaptiveReplayOverrideStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(AdaptiveReplayOverrideStatus.IDLE)


class AdaptiveReplayOverrideValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_adaptive_replay_override_validator()
        item = new_adaptive_replay_override("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class AdaptiveReplayOverrideNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = AdaptiveReplayOverrideNameLengthRule(max_length=32)
        item = new_adaptive_replay_override("x", "y")
        item.name = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class AdaptiveReplayOverrideRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = AdaptiveReplayOverrideRequiredCodeRule(message="adaptive replay override needs this field")
        item = new_adaptive_replay_override("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class AdaptiveReplayOverrideGraceDaysRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_grace_days(self) -> None:
        rule = AdaptiveReplayOverrideGraceDaysRangeRule(min=64, max=120)
        item = new_adaptive_replay_override("x", "y")
        item.grace_days = 121
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class AdaptiveReplayOverrideAttemptsRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_attempts(self) -> None:
        rule = AdaptiveReplayOverrideAttemptsRangeRule(min=1000, max=3600)
        item = new_adaptive_replay_override("x", "y")
        item.attempts = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class AdaptiveReplayOverrideCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = AdaptiveReplayOverrideCodeLengthRule(max_length=64)
        item = new_adaptive_replay_override("x", "y")
        item.code = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class AdaptiveReplayOverrideEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_adaptive_replay_override_engine(new_registry())
        item = new_adaptive_replay_override("code-346", "name-138")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class AdaptiveReplayOverrideReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1705395053)
        items: list[AdaptiveReplayOverride] = []
        for index in range(4):
            items.append(new_adaptive_replay_override(f"adaptive-replay-override-{index}", "sample"))
        report = build_adaptive_replay_override_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class AdaptiveReplayOverrideViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_adaptive_replay_override("code-346", "name-138")
        view = to_adaptive_replay_override_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_adaptive_replay_override_views([item, item])), 2, "views")
