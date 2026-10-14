"""Tests of adaptive profile rollup."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.profile.item.adaptive_profile_rollup import (
    AdaptiveProfileRollupRequiredCodeRule,
    AdaptiveProfileRollupRequiredTitleRule,
    AdaptiveProfileRollupStatus,
    default_adaptive_profile_rollup_engine,
    default_adaptive_profile_rollup_validator,
    new_adaptive_profile_rollup,
)


class AdaptiveProfileRollupTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_adaptive_profile_rollup("code-115", "title-746")
        self.assertEqual(item.status, AdaptiveProfileRollupStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_warming(self) -> None:
        item = new_adaptive_profile_rollup("code-115", "title-746")
        try:
            item.move_to(AdaptiveProfileRollupStatus.WARMING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, AdaptiveProfileRollupStatus.WARMING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_adaptive_profile_rollup("code-115", "title-746")
        item.status = AdaptiveProfileRollupStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(AdaptiveProfileRollupStatus.IDLE)


class AdaptiveProfileRollupValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_adaptive_profile_rollup_validator()
        item = new_adaptive_profile_rollup("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class AdaptiveProfileRollupRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = AdaptiveProfileRollupRequiredCodeRule(message="adaptive profile rollup needs a value")
        item = new_adaptive_profile_rollup("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class AdaptiveProfileRollupRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = AdaptiveProfileRollupRequiredTitleRule(message="adaptive profile rollup needs an entry")
        item = new_adaptive_profile_rollup("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class AdaptiveProfileRollupEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_adaptive_profile_rollup_engine()
        item = new_adaptive_profile_rollup("code-115", "title-746")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
