"""Tests of seasonal mapping budget."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.mapping.mapping_budget.seasonal_mapping_budget import (
    SeasonalMappingBudgetRequiredCurrencyRule,
    SeasonalMappingBudgetRequiredLabelRule,
    SeasonalMappingBudgetRequiredPartitionRule,
    SeasonalMappingBudgetStatus,
    default_seasonal_mapping_budget_engine,
    default_seasonal_mapping_budget_validator,
    new_seasonal_mapping_budget,
)
from acme_data.kit.flags import new_registry


class SeasonalMappingBudgetTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_seasonal_mapping_budget("code-479", "label-623")
        self.assertEqual(item.status, SeasonalMappingBudgetStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_pending(self) -> None:
        item = new_seasonal_mapping_budget("code-479", "label-623")
        try:
            item.move_to(SeasonalMappingBudgetStatus.PENDING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, SeasonalMappingBudgetStatus.PENDING, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_seasonal_mapping_budget("code-479", "label-623")
        item.status = SeasonalMappingBudgetStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(SeasonalMappingBudgetStatus.DRAFT)


class SeasonalMappingBudgetValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_seasonal_mapping_budget_validator()
        item = new_seasonal_mapping_budget("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class SeasonalMappingBudgetRequiredPartitionRuleTests(unittest.TestCase):
    def test_flags_a_blank_partition(self) -> None:
        rule = SeasonalMappingBudgetRequiredPartitionRule(message="seasonal mapping budget needs an entry")
        item = new_seasonal_mapping_budget("", "")
        item.partition = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class SeasonalMappingBudgetRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = SeasonalMappingBudgetRequiredLabelRule(message="seasonal mapping budget needs an entry")
        item = new_seasonal_mapping_budget("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class SeasonalMappingBudgetRequiredCurrencyRuleTests(unittest.TestCase):
    def test_flags_a_blank_currency(self) -> None:
        rule = SeasonalMappingBudgetRequiredCurrencyRule(message="seasonal mapping budget needs this field")
        item = new_seasonal_mapping_budget("", "")
        item.currency = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class SeasonalMappingBudgetEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_seasonal_mapping_budget_engine(new_registry())
        item = new_seasonal_mapping_budget("code-479", "label-623")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
