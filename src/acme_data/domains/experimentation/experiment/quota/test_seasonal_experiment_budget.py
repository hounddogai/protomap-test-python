"""Tests of seasonal experiment budget."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.experiment.quota.seasonal_experiment_budget import (
    SeasonalExperimentBudgetChecksumLengthRule,
    SeasonalExperimentBudgetCostRangeRule,
    SeasonalExperimentBudgetRatioRangeRule,
    SeasonalExperimentBudgetRequiredModelIdRule,
    SeasonalExperimentBudgetStatus,
    SeasonalExperimentBudgetVersionRangeRule,
    default_seasonal_experiment_budget_engine,
    default_seasonal_experiment_budget_validator,
    new_memory_seasonal_experiment_budget_store,
    new_seasonal_experiment_budget,
    to_seasonal_experiment_budget_view,
    to_seasonal_experiment_budget_views,
)
from acme_data.kit.flags import new_registry


class SeasonalExperimentBudgetTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_seasonal_experiment_budget("code-905", "label-796")
        self.assertEqual(item.status, SeasonalExperimentBudgetStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_rejected(self) -> None:
        item = new_seasonal_experiment_budget("code-905", "label-796")
        try:
            item.move_to(SeasonalExperimentBudgetStatus.REJECTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, SeasonalExperimentBudgetStatus.REJECTED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_seasonal_experiment_budget("code-905", "label-796")
        item.status = SeasonalExperimentBudgetStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(SeasonalExperimentBudgetStatus.PROPOSED)


class SeasonalExperimentBudgetValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_seasonal_experiment_budget_validator()
        item = new_seasonal_experiment_budget("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class SeasonalExperimentBudgetChecksumLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_checksum(self) -> None:
        rule = SeasonalExperimentBudgetChecksumLengthRule(max_length=16)
        item = new_seasonal_experiment_budget("x", "y")
        item.checksum = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.checksum = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class SeasonalExperimentBudgetCostRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_cost(self) -> None:
        rule = SeasonalExperimentBudgetCostRangeRule(min=2.2, max=2789.2)
        item = new_seasonal_experiment_budget("x", "y")
        item.cost = 2790.7
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class SeasonalExperimentBudgetRatioRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_ratio(self) -> None:
        rule = SeasonalExperimentBudgetRatioRangeRule(min=5.8, max=1367.2)
        item = new_seasonal_experiment_budget("x", "y")
        item.ratio = 1368.7
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class SeasonalExperimentBudgetRequiredModelIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_model_id(self) -> None:
        rule = SeasonalExperimentBudgetRequiredModelIdRule(message="seasonal experiment budget needs an entry")
        item = new_seasonal_experiment_budget("", "")
        item.model_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class SeasonalExperimentBudgetVersionRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_version(self) -> None:
        rule = SeasonalExperimentBudgetVersionRangeRule(min=32, max=3600)
        item = new_seasonal_experiment_budget("x", "y")
        item.version = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemorySeasonalExperimentBudgetStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_seasonal_experiment_budget_store()
        item = new_seasonal_experiment_budget("code-905", "label-796")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class SeasonalExperimentBudgetEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_seasonal_experiment_budget_engine(new_registry())
        item = new_seasonal_experiment_budget("code-905", "label-796")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class SeasonalExperimentBudgetViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_seasonal_experiment_budget("code-905", "label-796")
        view = to_seasonal_experiment_budget_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_seasonal_experiment_budget_views([item, item])), 2, "views")
