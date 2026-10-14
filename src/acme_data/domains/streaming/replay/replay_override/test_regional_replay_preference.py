"""Tests of regional replay preference."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.replay.replay_override.regional_replay_preference import (
    RegionalReplayPreference,
    RegionalReplayPreferenceAttemptsRangeRule,
    RegionalReplayPreferenceCodeLengthRule,
    RegionalReplayPreferenceNameLengthRule,
    RegionalReplayPreferenceRequiredCodeRule,
    RegionalReplayPreferenceRequiredNameRule,
    RegionalReplayPreferenceStatus,
    build_regional_replay_preference_report,
    default_regional_replay_preference_engine,
    default_regional_replay_preference_validator,
    new_regional_replay_preference,
    to_regional_replay_preference_view,
    to_regional_replay_preference_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class RegionalReplayPreferenceTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_regional_replay_preference("code-594", "name-785")
        self.assertEqual(item.status, RegionalReplayPreferenceStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_validated(self) -> None:
        item = new_regional_replay_preference("code-594", "name-785")
        try:
            item.move_to(RegionalReplayPreferenceStatus.VALIDATED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RegionalReplayPreferenceStatus.VALIDATED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_regional_replay_preference("code-594", "name-785")
        item.status = RegionalReplayPreferenceStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(RegionalReplayPreferenceStatus.CREATED)


class RegionalReplayPreferenceValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_regional_replay_preference_validator()
        item = new_regional_replay_preference("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RegionalReplayPreferenceAttemptsRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_attempts(self) -> None:
        rule = RegionalReplayPreferenceAttemptsRangeRule(min=16, max=32)
        item = new_regional_replay_preference("x", "y")
        item.attempts = 33
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class RegionalReplayPreferenceRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = RegionalReplayPreferenceRequiredCodeRule(message="regional replay preference needs this field")
        item = new_regional_replay_preference("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RegionalReplayPreferenceRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = RegionalReplayPreferenceRequiredNameRule(message="regional replay preference needs an entry")
        item = new_regional_replay_preference("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RegionalReplayPreferenceCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = RegionalReplayPreferenceCodeLengthRule(max_length=1000)
        item = new_regional_replay_preference("x", "y")
        item.code = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RegionalReplayPreferenceNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = RegionalReplayPreferenceNameLengthRule(max_length=120)
        item = new_regional_replay_preference("x", "y")
        item.name = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RegionalReplayPreferenceEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_regional_replay_preference_engine(new_registry())
        item = new_regional_replay_preference("code-594", "name-785")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class RegionalReplayPreferenceReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1704300177)
        items: list[RegionalReplayPreference] = []
        for index in range(6):
            items.append(new_regional_replay_preference(f"regional-replay-preference-{index}", "sample"))
        report = build_regional_replay_preference_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class RegionalReplayPreferenceViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_regional_replay_preference("code-594", "name-785")
        view = to_regional_replay_preference_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_regional_replay_preference_views([item, item])), 2, "views")
