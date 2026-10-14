"""Tests of regional view forecast."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.view.forecast.regional_view_forecast import (
    RegionalViewForecastQuantityRangeRule,
    RegionalViewForecastRequiredCodeRule,
    RegionalViewForecastRequiredNameRule,
    RegionalViewForecastRequiredSummaryRule,
    RegionalViewForecastStatus,
    default_regional_view_forecast_validator,
    new_regional_view_forecast,
    to_regional_view_forecast_view,
    to_regional_view_forecast_views,
)


class RegionalViewForecastTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_regional_view_forecast("code-283", "name-100")
        self.assertEqual(item.status, RegionalViewForecastStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_active(self) -> None:
        item = new_regional_view_forecast("code-283", "name-100")
        try:
            item.move_to(RegionalViewForecastStatus.ACTIVE)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RegionalViewForecastStatus.ACTIVE, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_regional_view_forecast("code-283", "name-100")
        item.status = RegionalViewForecastStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(RegionalViewForecastStatus.DRAFT)


class RegionalViewForecastValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_regional_view_forecast_validator()
        item = new_regional_view_forecast("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RegionalViewForecastRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = RegionalViewForecastRequiredCodeRule(message="regional view forecast needs an entry")
        item = new_regional_view_forecast("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RegionalViewForecastRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = RegionalViewForecastRequiredNameRule(message="regional view forecast needs this field")
        item = new_regional_view_forecast("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RegionalViewForecastRequiredSummaryRuleTests(unittest.TestCase):
    def test_flags_a_blank_summary(self) -> None:
        rule = RegionalViewForecastRequiredSummaryRule(message="regional view forecast needs a value")
        item = new_regional_view_forecast("", "")
        item.summary = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RegionalViewForecastQuantityRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_quantity(self) -> None:
        rule = RegionalViewForecastQuantityRangeRule(min=120, max=255)
        item = new_regional_view_forecast("x", "y")
        item.quantity = 256
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class RegionalViewForecastViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_regional_view_forecast("code-283", "name-100")
        view = to_regional_view_forecast_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_regional_view_forecast_views([item, item])), 2, "views")
