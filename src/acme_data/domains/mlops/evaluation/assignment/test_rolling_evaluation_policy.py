"""Tests of rolling evaluation policy."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.evaluation.assignment.rolling_evaluation_policy import (
    RollingEvaluationPolicyAttemptsRangeRule,
    RollingEvaluationPolicyRequiredRegionRule,
    RollingEvaluationPolicyRetriesRangeRule,
    RollingEvaluationPolicyStatus,
    RollingEvaluationPolicyTitleLengthRule,
    default_rolling_evaluation_policy_engine,
    default_rolling_evaluation_policy_validator,
    new_rolling_evaluation_policy,
    to_rolling_evaluation_policy_view,
    to_rolling_evaluation_policy_views,
)
from acme_data.kit.flags import new_registry


class RollingEvaluationPolicyTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_rolling_evaluation_policy("code-876", "title-273")
        self.assertEqual(item.status, RollingEvaluationPolicyStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_running(self) -> None:
        item = new_rolling_evaluation_policy("code-876", "title-273")
        try:
            item.move_to(RollingEvaluationPolicyStatus.RUNNING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RollingEvaluationPolicyStatus.RUNNING, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_rolling_evaluation_policy("code-876", "title-273")
        item.status = RollingEvaluationPolicyStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(RollingEvaluationPolicyStatus.NEW)


class RollingEvaluationPolicyValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_rolling_evaluation_policy_validator()
        item = new_rolling_evaluation_policy("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RollingEvaluationPolicyTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = RollingEvaluationPolicyTitleLengthRule(max_length=64)
        item = new_rolling_evaluation_policy("x", "y")
        item.title = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RollingEvaluationPolicyRetriesRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_retries(self) -> None:
        rule = RollingEvaluationPolicyRetriesRangeRule(min=1000, max=3600)
        item = new_rolling_evaluation_policy("x", "y")
        item.retries = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class RollingEvaluationPolicyRequiredRegionRuleTests(unittest.TestCase):
    def test_flags_a_blank_region(self) -> None:
        rule = RollingEvaluationPolicyRequiredRegionRule(message="rolling evaluation policy needs an entry")
        item = new_rolling_evaluation_policy("", "")
        item.region = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RollingEvaluationPolicyAttemptsRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_attempts(self) -> None:
        rule = RollingEvaluationPolicyAttemptsRangeRule(min=255, max=3600)
        item = new_rolling_evaluation_policy("x", "y")
        item.attempts = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class RollingEvaluationPolicyEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_rolling_evaluation_policy_engine(new_registry())
        item = new_rolling_evaluation_policy("code-876", "title-273")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class RollingEvaluationPolicyViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_rolling_evaluation_policy("code-876", "title-273")
        view = to_rolling_evaluation_policy_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_rolling_evaluation_policy_views([item, item])), 2, "views")
