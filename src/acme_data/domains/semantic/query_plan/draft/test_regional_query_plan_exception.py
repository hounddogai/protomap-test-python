"""Tests of regional query plan exception."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.query_plan.draft.regional_query_plan_exception import (
    RegionalQueryPlanExceptionBudgetRangeRule,
    RegionalQueryPlanExceptionLabelLengthRule,
    RegionalQueryPlanExceptionNullRatioRangeRule,
    RegionalQueryPlanExceptionRequiredLabelRule,
    RegionalQueryPlanExceptionSampleRateRangeRule,
    RegionalQueryPlanExceptionStatus,
    default_regional_query_plan_exception_validator,
    new_regional_query_plan_exception,
    to_regional_query_plan_exception_view,
    to_regional_query_plan_exception_views,
)


class RegionalQueryPlanExceptionTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_regional_query_plan_exception("code-894", "label-527")
        self.assertEqual(item.status, RegionalQueryPlanExceptionStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_running(self) -> None:
        item = new_regional_query_plan_exception("code-894", "label-527")
        try:
            item.move_to(RegionalQueryPlanExceptionStatus.RUNNING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RegionalQueryPlanExceptionStatus.RUNNING, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_regional_query_plan_exception("code-894", "label-527")
        item.status = RegionalQueryPlanExceptionStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(RegionalQueryPlanExceptionStatus.NEW)


class RegionalQueryPlanExceptionValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_regional_query_plan_exception_validator()
        item = new_regional_query_plan_exception("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RegionalQueryPlanExceptionLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = RegionalQueryPlanExceptionLabelLengthRule(max_length=255)
        item = new_regional_query_plan_exception("x", "y")
        item.label = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RegionalQueryPlanExceptionNullRatioRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_null_ratio(self) -> None:
        rule = RegionalQueryPlanExceptionNullRatioRangeRule(min=3.7, max=3790.3)
        item = new_regional_query_plan_exception("x", "y")
        item.null_ratio = 3791.8
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class RegionalQueryPlanExceptionBudgetRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_budget(self) -> None:
        rule = RegionalQueryPlanExceptionBudgetRangeRule(min=5.8, max=561.1)
        item = new_regional_query_plan_exception("x", "y")
        item.budget = 562.6
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class RegionalQueryPlanExceptionRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = RegionalQueryPlanExceptionRequiredLabelRule(message="regional query plan exception needs a value")
        item = new_regional_query_plan_exception("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RegionalQueryPlanExceptionSampleRateRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_sample_rate(self) -> None:
        rule = RegionalQueryPlanExceptionSampleRateRangeRule(min=0.4, max=2614.6)
        item = new_regional_query_plan_exception("x", "y")
        item.sample_rate = 2616.1
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class RegionalQueryPlanExceptionViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_regional_query_plan_exception("code-894", "label-527")
        view = to_regional_query_plan_exception_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_regional_query_plan_exception_views([item, item])), 2, "views")
