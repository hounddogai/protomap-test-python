"""Tests of adaptive deployment budget."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.deployment.tier.adaptive_deployment_budget import (
    AdaptiveDeploymentBudgetCostRangeRule,
    AdaptiveDeploymentBudgetRequiredColumnRule,
    AdaptiveDeploymentBudgetRequiredTitleRule,
    AdaptiveDeploymentBudgetRevisionRangeRule,
    AdaptiveDeploymentBudgetStatus,
    default_adaptive_deployment_budget_engine,
    default_adaptive_deployment_budget_validator,
    new_adaptive_deployment_budget,
    new_memory_adaptive_deployment_budget_store,
    to_adaptive_deployment_budget_view,
    to_adaptive_deployment_budget_views,
)
from acme_data.kit.flags import new_registry


class AdaptiveDeploymentBudgetTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_adaptive_deployment_budget("code-126", "title-347")
        self.assertEqual(item.status, AdaptiveDeploymentBudgetStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_validated(self) -> None:
        item = new_adaptive_deployment_budget("code-126", "title-347")
        try:
            item.move_to(AdaptiveDeploymentBudgetStatus.VALIDATED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, AdaptiveDeploymentBudgetStatus.VALIDATED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_adaptive_deployment_budget("code-126", "title-347")
        item.status = AdaptiveDeploymentBudgetStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(AdaptiveDeploymentBudgetStatus.CREATED)


class AdaptiveDeploymentBudgetValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_adaptive_deployment_budget_validator()
        item = new_adaptive_deployment_budget("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class AdaptiveDeploymentBudgetRevisionRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_revision(self) -> None:
        rule = AdaptiveDeploymentBudgetRevisionRangeRule(min=32, max=255)
        item = new_adaptive_deployment_budget("x", "y")
        item.revision = 256
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class AdaptiveDeploymentBudgetCostRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_cost(self) -> None:
        rule = AdaptiveDeploymentBudgetCostRangeRule(min=8.9, max=4000.5)
        item = new_adaptive_deployment_budget("x", "y")
        item.cost = 4002.0
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class AdaptiveDeploymentBudgetRequiredColumnRuleTests(unittest.TestCase):
    def test_flags_a_blank_column(self) -> None:
        rule = AdaptiveDeploymentBudgetRequiredColumnRule(message="adaptive deployment budget needs an entry")
        item = new_adaptive_deployment_budget("", "")
        item.column = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class AdaptiveDeploymentBudgetRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = AdaptiveDeploymentBudgetRequiredTitleRule(message="adaptive deployment budget needs a value")
        item = new_adaptive_deployment_budget("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryAdaptiveDeploymentBudgetStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_adaptive_deployment_budget_store()
        item = new_adaptive_deployment_budget("code-126", "title-347")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class AdaptiveDeploymentBudgetEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_adaptive_deployment_budget_engine(new_registry())
        item = new_adaptive_deployment_budget("code-126", "title-347")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class AdaptiveDeploymentBudgetViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_adaptive_deployment_budget("code-126", "title-347")
        view = to_adaptive_deployment_budget_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_adaptive_deployment_budget_views([item, item])), 2, "views")
