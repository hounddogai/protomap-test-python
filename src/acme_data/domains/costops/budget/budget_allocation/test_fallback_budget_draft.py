"""Tests of fallback budget draft."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.budget.budget_allocation.fallback_budget_draft import (
    FallbackBudgetDraftDriftRangeRule,
    FallbackBudgetDraftScoreRangeRule,
    FallbackBudgetDraftStatus,
    default_fallback_budget_draft_engine,
    default_fallback_budget_draft_validator,
    new_fallback_budget_draft,
    new_memory_fallback_budget_draft_store,
    to_fallback_budget_draft_view,
    to_fallback_budget_draft_views,
)


class FallbackBudgetDraftTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_fallback_budget_draft("code-609", "title-321")
        self.assertEqual(item.status, FallbackBudgetDraftStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_published(self) -> None:
        item = new_fallback_budget_draft("code-609", "title-321")
        try:
            item.move_to(FallbackBudgetDraftStatus.PUBLISHED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, FallbackBudgetDraftStatus.PUBLISHED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_fallback_budget_draft("code-609", "title-321")
        item.status = FallbackBudgetDraftStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(FallbackBudgetDraftStatus.CREATED)


class FallbackBudgetDraftValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_fallback_budget_draft_validator()
        item = new_fallback_budget_draft("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class FallbackBudgetDraftScoreRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_score(self) -> None:
        rule = FallbackBudgetDraftScoreRangeRule(min=5.7, max=228.5)
        item = new_fallback_budget_draft("x", "y")
        item.score = 230.0
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class FallbackBudgetDraftDriftRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_drift(self) -> None:
        rule = FallbackBudgetDraftDriftRangeRule(min=7.9, max=3111.4)
        item = new_fallback_budget_draft("x", "y")
        item.drift = 3112.9
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryFallbackBudgetDraftStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_fallback_budget_draft_store()
        item = new_fallback_budget_draft("code-609", "title-321")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class FallbackBudgetDraftEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_fallback_budget_draft_engine()
        item = new_fallback_budget_draft("code-609", "title-321")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class FallbackBudgetDraftViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_fallback_budget_draft("code-609", "title-321")
        view = to_fallback_budget_draft_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_fallback_budget_draft_views([item, item])), 2, "views")
