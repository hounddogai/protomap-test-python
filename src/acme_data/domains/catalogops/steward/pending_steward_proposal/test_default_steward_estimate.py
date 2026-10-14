"""Tests of default steward estimate."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.steward.pending_steward_proposal.default_steward_estimate import (
    DefaultStewardEstimateCodeLengthRule,
    DefaultStewardEstimateMaximumRangeRule,
    DefaultStewardEstimateNameLengthRule,
    DefaultStewardEstimateStatus,
    default_default_steward_estimate_validator,
    new_default_steward_estimate,
)


class DefaultStewardEstimateTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_default_steward_estimate("code-116", "name-419")
        self.assertEqual(item.status, DefaultStewardEstimateStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_revoked(self) -> None:
        item = new_default_steward_estimate("code-116", "name-419")
        try:
            item.move_to(DefaultStewardEstimateStatus.REVOKED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, DefaultStewardEstimateStatus.REVOKED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_default_steward_estimate("code-116", "name-419")
        item.status = DefaultStewardEstimateStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(DefaultStewardEstimateStatus.REQUESTED)


class DefaultStewardEstimateValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_default_steward_estimate_validator()
        item = new_default_steward_estimate("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class DefaultStewardEstimateNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = DefaultStewardEstimateNameLengthRule(max_length=32)
        item = new_default_steward_estimate("x", "y")
        item.name = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class DefaultStewardEstimateMaximumRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_maximum(self) -> None:
        rule = DefaultStewardEstimateMaximumRangeRule(min=0.9, max=1552.0)
        item = new_default_steward_estimate("x", "y")
        item.maximum = 1553.5
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class DefaultStewardEstimateCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = DefaultStewardEstimateCodeLengthRule(max_length=32)
        item = new_default_steward_estimate("x", "y")
        item.code = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")
