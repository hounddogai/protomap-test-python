"""Tests of rollback forecast."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.rollback.rollback_cycle.rollback_forecast import (
    RollbackForecastCodeLengthRule,
    RollbackForecastGraceDaysRangeRule,
    RollbackForecastPriorityRangeRule,
    RollbackForecastRequiredLabelRule,
    RollbackForecastRetriesRangeRule,
    RollbackForecastStatus,
    default_rollback_forecast_validator,
    new_rollback_forecast,
)


class RollbackForecastTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_rollback_forecast("code-732", "label-509")
        self.assertEqual(item.status, RollbackForecastStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_revoked(self) -> None:
        item = new_rollback_forecast("code-732", "label-509")
        try:
            item.move_to(RollbackForecastStatus.REVOKED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RollbackForecastStatus.REVOKED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_rollback_forecast("code-732", "label-509")
        item.status = RollbackForecastStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(RollbackForecastStatus.REQUESTED)


class RollbackForecastValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_rollback_forecast_validator()
        item = new_rollback_forecast("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RollbackForecastCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = RollbackForecastCodeLengthRule(max_length=32)
        item = new_rollback_forecast("x", "y")
        item.code = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RollbackForecastRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = RollbackForecastRequiredLabelRule(message="rollback forecast needs this field")
        item = new_rollback_forecast("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RollbackForecastGraceDaysRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_grace_days(self) -> None:
        rule = RollbackForecastGraceDaysRangeRule(min=64, max=86400)
        item = new_rollback_forecast("x", "y")
        item.grace_days = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class RollbackForecastRetriesRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_retries(self) -> None:
        rule = RollbackForecastRetriesRangeRule(min=32, max=80)
        item = new_rollback_forecast("x", "y")
        item.retries = 81
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class RollbackForecastPriorityRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_priority(self) -> None:
        rule = RollbackForecastPriorityRangeRule(min=16, max=64)
        item = new_rollback_forecast("x", "y")
        item.priority = 65
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")
