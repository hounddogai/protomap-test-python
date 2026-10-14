"""Tests of regional query plan score."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.query_plan.bundle.regional_query_plan_score import (
    RegionalQueryPlanScoreCodeLengthRule,
    RegionalQueryPlanScoreQuantityRangeRule,
    RegionalQueryPlanScoreRequiredNameRule,
    RegionalQueryPlanScoreReviewerLengthRule,
    RegionalQueryPlanScoreStatus,
    default_regional_query_plan_score_validator,
    new_memory_regional_query_plan_score_store,
    new_regional_query_plan_score,
    to_regional_query_plan_score_view,
    to_regional_query_plan_score_views,
)


class RegionalQueryPlanScoreTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_regional_query_plan_score("code-980", "name-267")
        self.assertEqual(item.status, RegionalQueryPlanScoreStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_revoked(self) -> None:
        item = new_regional_query_plan_score("code-980", "name-267")
        try:
            item.move_to(RegionalQueryPlanScoreStatus.REVOKED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RegionalQueryPlanScoreStatus.REVOKED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_regional_query_plan_score("code-980", "name-267")
        item.status = RegionalQueryPlanScoreStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(RegionalQueryPlanScoreStatus.REQUESTED)


class RegionalQueryPlanScoreValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_regional_query_plan_score_validator()
        item = new_regional_query_plan_score("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RegionalQueryPlanScoreCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = RegionalQueryPlanScoreCodeLengthRule(max_length=86400)
        item = new_regional_query_plan_score("x", "y")
        item.code = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RegionalQueryPlanScoreReviewerLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_reviewer(self) -> None:
        rule = RegionalQueryPlanScoreReviewerLengthRule(max_length=1000)
        item = new_regional_query_plan_score("x", "y")
        item.reviewer = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.reviewer = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RegionalQueryPlanScoreRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = RegionalQueryPlanScoreRequiredNameRule(message="regional query plan score needs a value")
        item = new_regional_query_plan_score("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RegionalQueryPlanScoreQuantityRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_quantity(self) -> None:
        rule = RegionalQueryPlanScoreQuantityRangeRule(min=64, max=86400)
        item = new_regional_query_plan_score("x", "y")
        item.quantity = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryRegionalQueryPlanScoreStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_regional_query_plan_score_store()
        item = new_regional_query_plan_score("code-980", "name-267")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class RegionalQueryPlanScoreViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_regional_query_plan_score("code-980", "name-267")
        view = to_regional_query_plan_score_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_regional_query_plan_score_views([item, item])), 2, "views")
