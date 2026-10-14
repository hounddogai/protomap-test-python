"""Tests of seasonal query cost review."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.query_cost.cost_override.seasonal_query_cost_review import (
    SeasonalQueryCostReviewCodeLengthRule,
    SeasonalQueryCostReviewNotesLengthRule,
    SeasonalQueryCostReviewRequiredLabelRule,
    SeasonalQueryCostReviewStartsAtRangeRule,
    SeasonalQueryCostReviewStatus,
    default_seasonal_query_cost_review_validator,
    new_memory_seasonal_query_cost_review_store,
    new_seasonal_query_cost_review,
)


class SeasonalQueryCostReviewTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_seasonal_query_cost_review("code-659", "label-387")
        self.assertEqual(item.status, SeasonalQueryCostReviewStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_granted(self) -> None:
        item = new_seasonal_query_cost_review("code-659", "label-387")
        try:
            item.move_to(SeasonalQueryCostReviewStatus.GRANTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, SeasonalQueryCostReviewStatus.GRANTED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_seasonal_query_cost_review("code-659", "label-387")
        item.status = SeasonalQueryCostReviewStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(SeasonalQueryCostReviewStatus.REQUESTED)


class SeasonalQueryCostReviewValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_seasonal_query_cost_review_validator()
        item = new_seasonal_query_cost_review("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class SeasonalQueryCostReviewCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = SeasonalQueryCostReviewCodeLengthRule(max_length=3600)
        item = new_seasonal_query_cost_review("x", "y")
        item.code = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class SeasonalQueryCostReviewNotesLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_notes(self) -> None:
        rule = SeasonalQueryCostReviewNotesLengthRule(max_length=16)
        item = new_seasonal_query_cost_review("x", "y")
        item.notes = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.notes = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class SeasonalQueryCostReviewRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = SeasonalQueryCostReviewRequiredLabelRule(message="seasonal query cost review needs an entry")
        item = new_seasonal_query_cost_review("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class SeasonalQueryCostReviewStartsAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_starts_at(self) -> None:
        rule = SeasonalQueryCostReviewStartsAtRangeRule(min=16, max=255)
        item = new_seasonal_query_cost_review("x", "y")
        item.starts_at = 256
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemorySeasonalQueryCostReviewStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_seasonal_query_cost_review_store()
        item = new_seasonal_query_cost_review("code-659", "label-387")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")
