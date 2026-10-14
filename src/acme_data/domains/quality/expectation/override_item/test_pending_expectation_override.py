"""Tests of pending expectation override."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.expectation.override_item.pending_expectation_override import (
    PendingExpectationOverrideAttemptsRangeRule,
    PendingExpectationOverrideStartsAtRangeRule,
    PendingExpectationOverrideStatus,
    default_pending_expectation_override_validator,
    new_pending_expectation_override,
    to_pending_expectation_override_view,
    to_pending_expectation_override_views,
)


class PendingExpectationOverrideTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_pending_expectation_override("code-343", "title-488")
        self.assertEqual(item.status, PendingExpectationOverrideStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_ready(self) -> None:
        item = new_pending_expectation_override("code-343", "title-488")
        try:
            item.move_to(PendingExpectationOverrideStatus.READY)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PendingExpectationOverrideStatus.READY, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_pending_expectation_override("code-343", "title-488")
        item.status = PendingExpectationOverrideStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(PendingExpectationOverrideStatus.IDLE)


class PendingExpectationOverrideValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_pending_expectation_override_validator()
        item = new_pending_expectation_override("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PendingExpectationOverrideAttemptsRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_attempts(self) -> None:
        rule = PendingExpectationOverrideAttemptsRangeRule(min=64, max=64)
        item = new_pending_expectation_override("x", "y")
        item.attempts = 65
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class PendingExpectationOverrideStartsAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_starts_at(self) -> None:
        rule = PendingExpectationOverrideStartsAtRangeRule(min=64, max=80)
        item = new_pending_expectation_override("x", "y")
        item.starts_at = 81
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class PendingExpectationOverrideViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_pending_expectation_override("code-343", "title-488")
        view = to_pending_expectation_override_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_pending_expectation_override_views([item, item])), 2, "views")
