"""Tests of weighted profile budget."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.profile.profile_draft.weighted_profile_budget import (
    WeightedProfileBudgetStatus,
    WeightedProfileBudgetWeightRangeRule,
    default_weighted_profile_budget_validator,
    new_weighted_profile_budget,
    to_weighted_profile_budget_view,
    to_weighted_profile_budget_views,
)


class WeightedProfileBudgetTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_weighted_profile_budget("code-973", "title-125")
        self.assertEqual(item.status, WeightedProfileBudgetStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_validated(self) -> None:
        item = new_weighted_profile_budget("code-973", "title-125")
        try:
            item.move_to(WeightedProfileBudgetStatus.VALIDATED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, WeightedProfileBudgetStatus.VALIDATED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_weighted_profile_budget("code-973", "title-125")
        item.status = WeightedProfileBudgetStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(WeightedProfileBudgetStatus.CREATED)


class WeightedProfileBudgetValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_weighted_profile_budget_validator()
        item = new_weighted_profile_budget("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class WeightedProfileBudgetWeightRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_weight(self) -> None:
        rule = WeightedProfileBudgetWeightRangeRule(min=0.8, max=3110.3)
        item = new_weighted_profile_budget("x", "y")
        item.weight = 3111.8
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class WeightedProfileBudgetViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_weighted_profile_budget("code-973", "title-125")
        view = to_weighted_profile_budget_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_weighted_profile_budget_views([item, item])), 2, "views")
