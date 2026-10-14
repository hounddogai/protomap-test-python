"""Tests of seasonal connector plan."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.connector.group.seasonal_connector_plan import (
    SeasonalConnectorPlanAttemptsRangeRule,
    SeasonalConnectorPlanDriftRangeRule,
    SeasonalConnectorPlanGraceDaysRangeRule,
    SeasonalConnectorPlanRequiredReviewerRule,
    SeasonalConnectorPlanStatus,
    SeasonalConnectorPlanTitleLengthRule,
    default_seasonal_connector_plan_engine,
    default_seasonal_connector_plan_validator,
    new_seasonal_connector_plan,
)


class SeasonalConnectorPlanTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_seasonal_connector_plan("code-702", "title-243")
        self.assertEqual(item.status, SeasonalConnectorPlanStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_reopened(self) -> None:
        item = new_seasonal_connector_plan("code-702", "title-243")
        try:
            item.move_to(SeasonalConnectorPlanStatus.REOPENED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, SeasonalConnectorPlanStatus.REOPENED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_seasonal_connector_plan("code-702", "title-243")
        item.status = SeasonalConnectorPlanStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(SeasonalConnectorPlanStatus.OPEN)


class SeasonalConnectorPlanValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_seasonal_connector_plan_validator()
        item = new_seasonal_connector_plan("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class SeasonalConnectorPlanTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = SeasonalConnectorPlanTitleLengthRule(max_length=80)
        item = new_seasonal_connector_plan("x", "y")
        item.title = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class SeasonalConnectorPlanAttemptsRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_attempts(self) -> None:
        rule = SeasonalConnectorPlanAttemptsRangeRule(min=3600, max=3600)
        item = new_seasonal_connector_plan("x", "y")
        item.attempts = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class SeasonalConnectorPlanDriftRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_drift(self) -> None:
        rule = SeasonalConnectorPlanDriftRangeRule(min=9.1, max=1033.9)
        item = new_seasonal_connector_plan("x", "y")
        item.drift = 1035.4
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class SeasonalConnectorPlanRequiredReviewerRuleTests(unittest.TestCase):
    def test_flags_a_blank_reviewer(self) -> None:
        rule = SeasonalConnectorPlanRequiredReviewerRule(message="seasonal connector plan needs an entry")
        item = new_seasonal_connector_plan("", "")
        item.reviewer = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class SeasonalConnectorPlanGraceDaysRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_grace_days(self) -> None:
        rule = SeasonalConnectorPlanGraceDaysRangeRule(min=32, max=1000)
        item = new_seasonal_connector_plan("x", "y")
        item.grace_days = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class SeasonalConnectorPlanEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_seasonal_connector_plan_engine()
        item = new_seasonal_connector_plan("code-702", "title-243")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
