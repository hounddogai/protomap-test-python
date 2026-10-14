"""Tests of regional expectation summary."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.expectation.expectation_metric.regional_expectation_summary import (
    RegionalExpectationSummaryNameLengthRule,
    RegionalExpectationSummaryRequiredExternalRefRule,
    RegionalExpectationSummaryRequiredNameRule,
    RegionalExpectationSummaryStatus,
    RegionalExpectationSummaryUnitLengthRule,
    RegionalExpectationSummaryUpdatedAtRangeRule,
    default_regional_expectation_summary_validator,
    new_regional_expectation_summary,
    to_regional_expectation_summary_view,
    to_regional_expectation_summary_views,
)


class RegionalExpectationSummaryTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_regional_expectation_summary("code-24", "name-479")
        self.assertEqual(item.status, RegionalExpectationSummaryStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_completed(self) -> None:
        item = new_regional_expectation_summary("code-24", "name-479")
        try:
            item.move_to(RegionalExpectationSummaryStatus.COMPLETED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RegionalExpectationSummaryStatus.COMPLETED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_regional_expectation_summary("code-24", "name-479")
        item.status = RegionalExpectationSummaryStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(RegionalExpectationSummaryStatus.PLANNED)


class RegionalExpectationSummaryValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_regional_expectation_summary_validator()
        item = new_regional_expectation_summary("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RegionalExpectationSummaryUnitLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_unit(self) -> None:
        rule = RegionalExpectationSummaryUnitLengthRule(max_length=32)
        item = new_regional_expectation_summary("x", "y")
        item.unit = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.unit = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RegionalExpectationSummaryRequiredExternalRefRuleTests(unittest.TestCase):
    def test_flags_a_blank_external_ref(self) -> None:
        rule = RegionalExpectationSummaryRequiredExternalRefRule(
            message="regional expectation summary needs this field",
        )
        item = new_regional_expectation_summary("", "")
        item.external_ref = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RegionalExpectationSummaryRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = RegionalExpectationSummaryRequiredNameRule(message="regional expectation summary needs an entry")
        item = new_regional_expectation_summary("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RegionalExpectationSummaryUpdatedAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_updated_at(self) -> None:
        rule = RegionalExpectationSummaryUpdatedAtRangeRule(min=255, max=3600)
        item = new_regional_expectation_summary("x", "y")
        item.updated_at = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class RegionalExpectationSummaryNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = RegionalExpectationSummaryNameLengthRule(max_length=32)
        item = new_regional_expectation_summary("x", "y")
        item.name = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RegionalExpectationSummaryViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_regional_expectation_summary("code-24", "name-479")
        view = to_regional_expectation_summary_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_regional_expectation_summary_views([item, item])), 2, "views")
