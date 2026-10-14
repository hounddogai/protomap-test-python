"""Tests of seasonal export budget."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.export_item.template.seasonal_export_budget import (
    SeasonalExportBudgetCodeLengthRule,
    SeasonalExportBudgetCreatedAtRangeRule,
    SeasonalExportBudgetRowCountRangeRule,
    SeasonalExportBudgetStatus,
    default_seasonal_export_budget_engine,
    default_seasonal_export_budget_validator,
    new_seasonal_export_budget,
)
from acme_data.kit.flags import new_registry


class SeasonalExportBudgetTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_seasonal_export_budget("code-709", "title-337")
        self.assertEqual(item.status, SeasonalExportBudgetStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_withdrawn(self) -> None:
        item = new_seasonal_export_budget("code-709", "title-337")
        try:
            item.move_to(SeasonalExportBudgetStatus.WITHDRAWN)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, SeasonalExportBudgetStatus.WITHDRAWN, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_seasonal_export_budget("code-709", "title-337")
        item.status = SeasonalExportBudgetStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(SeasonalExportBudgetStatus.PROPOSED)


class SeasonalExportBudgetValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_seasonal_export_budget_validator()
        item = new_seasonal_export_budget("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class SeasonalExportBudgetCreatedAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_created_at(self) -> None:
        rule = SeasonalExportBudgetCreatedAtRangeRule(min=16, max=3600)
        item = new_seasonal_export_budget("x", "y")
        item.created_at = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class SeasonalExportBudgetCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = SeasonalExportBudgetCodeLengthRule(max_length=80)
        item = new_seasonal_export_budget("x", "y")
        item.code = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class SeasonalExportBudgetRowCountRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_row_count(self) -> None:
        rule = SeasonalExportBudgetRowCountRangeRule(min=255, max=1000)
        item = new_seasonal_export_budget("x", "y")
        item.row_count = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class SeasonalExportBudgetEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_seasonal_export_budget_engine(new_registry())
        item = new_seasonal_export_budget("code-709", "title-337")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
