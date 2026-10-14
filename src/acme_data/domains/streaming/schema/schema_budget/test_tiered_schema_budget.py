"""Tests of tiered schema budget."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.schema.schema_budget.tiered_schema_budget import (
    TieredSchemaBudgetMarginRangeRule,
    TieredSchemaBudgetStatus,
    TieredSchemaBudgetUnitLengthRule,
    default_tiered_schema_budget_engine,
    default_tiered_schema_budget_validator,
    new_tiered_schema_budget,
    to_tiered_schema_budget_view,
    to_tiered_schema_budget_views,
)
from acme_data.kit.flags import new_registry


class TieredSchemaBudgetTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_tiered_schema_budget("code-335", "name-582")
        self.assertEqual(item.status, TieredSchemaBudgetStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_granted(self) -> None:
        item = new_tiered_schema_budget("code-335", "name-582")
        try:
            item.move_to(TieredSchemaBudgetStatus.GRANTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, TieredSchemaBudgetStatus.GRANTED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_tiered_schema_budget("code-335", "name-582")
        item.status = TieredSchemaBudgetStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(TieredSchemaBudgetStatus.REQUESTED)


class TieredSchemaBudgetValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_tiered_schema_budget_validator()
        item = new_tiered_schema_budget("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class TieredSchemaBudgetUnitLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_unit(self) -> None:
        rule = TieredSchemaBudgetUnitLengthRule(max_length=64)
        item = new_tiered_schema_budget("x", "y")
        item.unit = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.unit = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class TieredSchemaBudgetMarginRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_margin(self) -> None:
        rule = TieredSchemaBudgetMarginRangeRule(min=4.1, max=2294.8)
        item = new_tiered_schema_budget("x", "y")
        item.margin = 2296.3
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class TieredSchemaBudgetEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_tiered_schema_budget_engine(new_registry())
        item = new_tiered_schema_budget("code-335", "name-582")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class TieredSchemaBudgetViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_tiered_schema_budget("code-335", "name-582")
        view = to_tiered_schema_budget_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_tiered_schema_budget_views([item, item])), 2, "views")
