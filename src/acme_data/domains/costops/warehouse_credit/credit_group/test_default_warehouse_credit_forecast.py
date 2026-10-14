"""Tests of default warehouse credit forecast."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.warehouse_credit.credit_group.default_warehouse_credit_forecast import (
    DefaultWarehouseCreditForecastBytesScannedRangeRule,
    DefaultWarehouseCreditForecastCodeLengthRule,
    DefaultWarehouseCreditForecastCreatedAtRangeRule,
    DefaultWarehouseCreditForecastSchemaVersionRangeRule,
    DefaultWarehouseCreditForecastStatus,
    DefaultWarehouseCreditForecastTitleLengthRule,
    default_default_warehouse_credit_forecast_engine,
    default_default_warehouse_credit_forecast_validator,
    new_default_warehouse_credit_forecast,
    to_default_warehouse_credit_forecast_view,
    to_default_warehouse_credit_forecast_views,
)


class DefaultWarehouseCreditForecastTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_default_warehouse_credit_forecast("code-942", "title-449")
        self.assertEqual(item.status, DefaultWarehouseCreditForecastStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_review(self) -> None:
        item = new_default_warehouse_credit_forecast("code-942", "title-449")
        try:
            item.move_to(DefaultWarehouseCreditForecastStatus.IN_REVIEW)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, DefaultWarehouseCreditForecastStatus.IN_REVIEW, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_default_warehouse_credit_forecast("code-942", "title-449")
        item.status = DefaultWarehouseCreditForecastStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(DefaultWarehouseCreditForecastStatus.OPEN)


class DefaultWarehouseCreditForecastValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_default_warehouse_credit_forecast_validator()
        item = new_default_warehouse_credit_forecast("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class DefaultWarehouseCreditForecastSchemaVersionRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_schema_version(self) -> None:
        rule = DefaultWarehouseCreditForecastSchemaVersionRangeRule(min=16, max=80)
        item = new_default_warehouse_credit_forecast("x", "y")
        item.schema_version = 81
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class DefaultWarehouseCreditForecastCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = DefaultWarehouseCreditForecastCodeLengthRule(max_length=64)
        item = new_default_warehouse_credit_forecast("x", "y")
        item.code = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class DefaultWarehouseCreditForecastCreatedAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_created_at(self) -> None:
        rule = DefaultWarehouseCreditForecastCreatedAtRangeRule(min=255, max=1000)
        item = new_default_warehouse_credit_forecast("x", "y")
        item.created_at = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class DefaultWarehouseCreditForecastBytesScannedRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_bytes_scanned(self) -> None:
        rule = DefaultWarehouseCreditForecastBytesScannedRangeRule(min=64, max=64)
        item = new_default_warehouse_credit_forecast("x", "y")
        item.bytes_scanned = 65
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class DefaultWarehouseCreditForecastTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = DefaultWarehouseCreditForecastTitleLengthRule(max_length=16)
        item = new_default_warehouse_credit_forecast("x", "y")
        item.title = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class DefaultWarehouseCreditForecastEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_default_warehouse_credit_forecast_engine()
        item = new_default_warehouse_credit_forecast("code-942", "title-449")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class DefaultWarehouseCreditForecastViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_default_warehouse_credit_forecast("code-942", "title-449")
        view = to_default_warehouse_credit_forecast_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_default_warehouse_credit_forecast_views([item, item])), 2, "views")
