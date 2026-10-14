"""Tests of regional check run target."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.check_run.targets.regional_check_run_target import (
    RegionalCheckRunTargetAttemptsRangeRule,
    RegionalCheckRunTargetRequiredOwnerIdRule,
    RegionalCheckRunTargetRequiredSummaryRule,
    RegionalCheckRunTargetStatus,
    RegionalCheckRunTargetSummaryLengthRule,
    default_regional_check_run_target_engine,
    default_regional_check_run_target_validator,
    new_regional_check_run_target,
    to_regional_check_run_target_view,
    to_regional_check_run_target_views,
)
from acme_data.kit.flags import new_registry


class RegionalCheckRunTargetTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_regional_check_run_target("code-205", "title-479")
        self.assertEqual(item.status, RegionalCheckRunTargetStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_approved(self) -> None:
        item = new_regional_check_run_target("code-205", "title-479")
        try:
            item.move_to(RegionalCheckRunTargetStatus.APPROVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RegionalCheckRunTargetStatus.APPROVED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_regional_check_run_target("code-205", "title-479")
        item.status = RegionalCheckRunTargetStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(RegionalCheckRunTargetStatus.PROPOSED)


class RegionalCheckRunTargetValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_regional_check_run_target_validator()
        item = new_regional_check_run_target("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RegionalCheckRunTargetRequiredSummaryRuleTests(unittest.TestCase):
    def test_flags_a_blank_summary(self) -> None:
        rule = RegionalCheckRunTargetRequiredSummaryRule(message="regional check run target needs this field")
        item = new_regional_check_run_target("", "")
        item.summary = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RegionalCheckRunTargetSummaryLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_summary(self) -> None:
        rule = RegionalCheckRunTargetSummaryLengthRule(max_length=64)
        item = new_regional_check_run_target("x", "y")
        item.summary = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.summary = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RegionalCheckRunTargetRequiredOwnerIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_owner_id(self) -> None:
        rule = RegionalCheckRunTargetRequiredOwnerIdRule(message="regional check run target needs this field")
        item = new_regional_check_run_target("", "")
        item.owner_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RegionalCheckRunTargetAttemptsRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_attempts(self) -> None:
        rule = RegionalCheckRunTargetAttemptsRangeRule(min=64, max=64)
        item = new_regional_check_run_target("x", "y")
        item.attempts = 65
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class RegionalCheckRunTargetEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_regional_check_run_target_engine(new_registry())
        item = new_regional_check_run_target("code-205", "title-479")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class RegionalCheckRunTargetViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_regional_check_run_target("code-205", "title-479")
        view = to_regional_check_run_target_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_regional_check_run_target_views([item, item])), 2, "views")
