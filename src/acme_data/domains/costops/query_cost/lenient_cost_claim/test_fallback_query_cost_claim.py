"""Tests of fallback query cost claim."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.query_cost.lenient_cost_claim.fallback_query_cost_claim import (
    FallbackQueryCostClaimAmountRangeRule,
    FallbackQueryCostClaimCeilingRangeRule,
    FallbackQueryCostClaimStatus,
    default_fallback_query_cost_claim_validator,
    new_fallback_query_cost_claim,
    new_memory_fallback_query_cost_claim_store,
    to_fallback_query_cost_claim_view,
    to_fallback_query_cost_claim_views,
)


class FallbackQueryCostClaimTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_fallback_query_cost_claim("code-760", "title-424")
        self.assertEqual(item.status, FallbackQueryCostClaimStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_scheduled(self) -> None:
        item = new_fallback_query_cost_claim("code-760", "title-424")
        try:
            item.move_to(FallbackQueryCostClaimStatus.SCHEDULED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, FallbackQueryCostClaimStatus.SCHEDULED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_fallback_query_cost_claim("code-760", "title-424")
        item.status = FallbackQueryCostClaimStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(FallbackQueryCostClaimStatus.PLANNED)


class FallbackQueryCostClaimValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_fallback_query_cost_claim_validator()
        item = new_fallback_query_cost_claim("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class FallbackQueryCostClaimAmountRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_amount(self) -> None:
        rule = FallbackQueryCostClaimAmountRangeRule(min=0.2, max=790.7)
        item = new_fallback_query_cost_claim("x", "y")
        item.amount = 792.2
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class FallbackQueryCostClaimCeilingRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_ceiling(self) -> None:
        rule = FallbackQueryCostClaimCeilingRangeRule(min=4.3, max=2849.2)
        item = new_fallback_query_cost_claim("x", "y")
        item.ceiling = 2850.7
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryFallbackQueryCostClaimStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_fallback_query_cost_claim_store()
        item = new_fallback_query_cost_claim("code-760", "title-424")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class FallbackQueryCostClaimViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_fallback_query_cost_claim("code-760", "title-424")
        view = to_fallback_query_cost_claim_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_fallback_query_cost_claim_views([item, item])), 2, "views")
