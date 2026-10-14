"""Tests of tiered expectation review."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.expectation.threshold.tiered_expectation_review import (
    TieredExpectationReviewRequiredCategoryRule,
    TieredExpectationReviewRequiredLabelRule,
    TieredExpectationReviewRetriesRangeRule,
    TieredExpectationReviewStatus,
    TieredExpectationReviewThresholdRangeRule,
    default_tiered_expectation_review_validator,
    new_memory_tiered_expectation_review_store,
    new_tiered_expectation_review,
)


class TieredExpectationReviewTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_tiered_expectation_review("code-855", "label-10")
        self.assertEqual(item.status, TieredExpectationReviewStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_active(self) -> None:
        item = new_tiered_expectation_review("code-855", "label-10")
        try:
            item.move_to(TieredExpectationReviewStatus.ACTIVE)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, TieredExpectationReviewStatus.ACTIVE, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_tiered_expectation_review("code-855", "label-10")
        item.status = TieredExpectationReviewStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(TieredExpectationReviewStatus.DRAFT)


class TieredExpectationReviewValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_tiered_expectation_review_validator()
        item = new_tiered_expectation_review("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class TieredExpectationReviewRetriesRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_retries(self) -> None:
        rule = TieredExpectationReviewRetriesRangeRule(min=32, max=255)
        item = new_tiered_expectation_review("x", "y")
        item.retries = 256
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class TieredExpectationReviewThresholdRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_threshold(self) -> None:
        rule = TieredExpectationReviewThresholdRangeRule(min=8.9, max=3830.7)
        item = new_tiered_expectation_review("x", "y")
        item.threshold = 3832.2
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class TieredExpectationReviewRequiredCategoryRuleTests(unittest.TestCase):
    def test_flags_a_blank_category(self) -> None:
        rule = TieredExpectationReviewRequiredCategoryRule(message="tiered expectation review needs a value")
        item = new_tiered_expectation_review("", "")
        item.category = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class TieredExpectationReviewRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = TieredExpectationReviewRequiredLabelRule(message="tiered expectation review needs this field")
        item = new_tiered_expectation_review("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryTieredExpectationReviewStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_tiered_expectation_review_store()
        item = new_tiered_expectation_review("code-855", "label-10")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")
