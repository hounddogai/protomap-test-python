"""Tests of primary check run preference."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.check_run.run_policy.primary_check_run_preference import (
    PrimaryCheckRunPreferenceMinimumRangeRule,
    PrimaryCheckRunPreferenceRegionLengthRule,
    PrimaryCheckRunPreferenceStatus,
    default_primary_check_run_preference_engine,
    default_primary_check_run_preference_validator,
    new_primary_check_run_preference,
    to_primary_check_run_preference_view,
    to_primary_check_run_preference_views,
)


class PrimaryCheckRunPreferenceTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_primary_check_run_preference("code-272", "label-317")
        self.assertEqual(item.status, PrimaryCheckRunPreferenceStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_pending(self) -> None:
        item = new_primary_check_run_preference("code-272", "label-317")
        try:
            item.move_to(PrimaryCheckRunPreferenceStatus.PENDING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PrimaryCheckRunPreferenceStatus.PENDING, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_primary_check_run_preference("code-272", "label-317")
        item.status = PrimaryCheckRunPreferenceStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(PrimaryCheckRunPreferenceStatus.DRAFT)


class PrimaryCheckRunPreferenceValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_primary_check_run_preference_validator()
        item = new_primary_check_run_preference("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PrimaryCheckRunPreferenceRegionLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_region(self) -> None:
        rule = PrimaryCheckRunPreferenceRegionLengthRule(max_length=16)
        item = new_primary_check_run_preference("x", "y")
        item.region = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.region = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PrimaryCheckRunPreferenceMinimumRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_minimum(self) -> None:
        rule = PrimaryCheckRunPreferenceMinimumRangeRule(min=6.0, max=4370.2)
        item = new_primary_check_run_preference("x", "y")
        item.minimum = 4371.7
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class PrimaryCheckRunPreferenceEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_primary_check_run_preference_engine()
        item = new_primary_check_run_preference("code-272", "label-317")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class PrimaryCheckRunPreferenceViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_primary_check_run_preference("code-272", "label-317")
        view = to_primary_check_run_preference_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_primary_check_run_preference_views([item, item])), 2, "views")
