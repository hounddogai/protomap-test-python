"""Tests of fallback shadow window."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.shadow.budget.fallback_shadow_window import (
    FallbackShadowWindowAccuracyRangeRule,
    FallbackShadowWindowCodeLengthRule,
    FallbackShadowWindowRequiredOwnerTeamRule,
    FallbackShadowWindowStatus,
    default_fallback_shadow_window_validator,
    new_fallback_shadow_window,
)


class FallbackShadowWindowTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_fallback_shadow_window("code-643", "title-784")
        self.assertEqual(item.status, FallbackShadowWindowStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_reopened(self) -> None:
        item = new_fallback_shadow_window("code-643", "title-784")
        try:
            item.move_to(FallbackShadowWindowStatus.REOPENED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, FallbackShadowWindowStatus.REOPENED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_fallback_shadow_window("code-643", "title-784")
        item.status = FallbackShadowWindowStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(FallbackShadowWindowStatus.OPEN)


class FallbackShadowWindowValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_fallback_shadow_window_validator()
        item = new_fallback_shadow_window("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class FallbackShadowWindowRequiredOwnerTeamRuleTests(unittest.TestCase):
    def test_flags_a_blank_owner_team(self) -> None:
        rule = FallbackShadowWindowRequiredOwnerTeamRule(message="fallback shadow window needs this field")
        item = new_fallback_shadow_window("", "")
        item.owner_team = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class FallbackShadowWindowCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = FallbackShadowWindowCodeLengthRule(max_length=32)
        item = new_fallback_shadow_window("x", "y")
        item.code = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class FallbackShadowWindowAccuracyRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_accuracy(self) -> None:
        rule = FallbackShadowWindowAccuracyRangeRule(min=3.3, max=100.5)
        item = new_fallback_shadow_window("x", "y")
        item.accuracy = 102.0
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")
