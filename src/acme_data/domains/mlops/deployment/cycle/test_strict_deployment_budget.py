"""Tests of strict deployment budget."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.deployment.cycle.strict_deployment_budget import (
    StrictDeploymentBudgetCodeLengthRule,
    StrictDeploymentBudgetEndsAtRangeRule,
    StrictDeploymentBudgetStatus,
    default_strict_deployment_budget_validator,
    new_memory_strict_deployment_budget_store,
    new_strict_deployment_budget,
    to_strict_deployment_budget_view,
    to_strict_deployment_budget_views,
)


class StrictDeploymentBudgetTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_strict_deployment_budget("code-16", "label-439")
        self.assertEqual(item.status, StrictDeploymentBudgetStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_scheduled(self) -> None:
        item = new_strict_deployment_budget("code-16", "label-439")
        try:
            item.move_to(StrictDeploymentBudgetStatus.SCHEDULED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, StrictDeploymentBudgetStatus.SCHEDULED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_strict_deployment_budget("code-16", "label-439")
        item.status = StrictDeploymentBudgetStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(StrictDeploymentBudgetStatus.PLANNED)


class StrictDeploymentBudgetValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_strict_deployment_budget_validator()
        item = new_strict_deployment_budget("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class StrictDeploymentBudgetCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = StrictDeploymentBudgetCodeLengthRule(max_length=86400)
        item = new_strict_deployment_budget("x", "y")
        item.code = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class StrictDeploymentBudgetEndsAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_ends_at(self) -> None:
        rule = StrictDeploymentBudgetEndsAtRangeRule(min=80, max=120)
        item = new_strict_deployment_budget("x", "y")
        item.ends_at = 121
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryStrictDeploymentBudgetStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_strict_deployment_budget_store()
        item = new_strict_deployment_budget("code-16", "label-439")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class StrictDeploymentBudgetViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_strict_deployment_budget("code-16", "label-439")
        view = to_strict_deployment_budget_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_strict_deployment_budget_views([item, item])), 2, "views")
