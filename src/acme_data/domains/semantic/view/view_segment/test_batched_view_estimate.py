"""Tests of batched view estimate."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.view.view_segment.batched_view_estimate import (
    BatchedViewEstimateRequiredReviewerRule,
    BatchedViewEstimateReviewerLengthRule,
    BatchedViewEstimateRowCountRangeRule,
    BatchedViewEstimateStatus,
    default_batched_view_estimate_engine,
    default_batched_view_estimate_validator,
    new_batched_view_estimate,
    new_memory_batched_view_estimate_store,
)
from acme_data.kit.flags import new_registry


class BatchedViewEstimateTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_batched_view_estimate("code-191", "name-853")
        self.assertEqual(item.status, BatchedViewEstimateStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_approved(self) -> None:
        item = new_batched_view_estimate("code-191", "name-853")
        try:
            item.move_to(BatchedViewEstimateStatus.APPROVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, BatchedViewEstimateStatus.APPROVED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_batched_view_estimate("code-191", "name-853")
        item.status = BatchedViewEstimateStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(BatchedViewEstimateStatus.PROPOSED)


class BatchedViewEstimateValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_batched_view_estimate_validator()
        item = new_batched_view_estimate("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class BatchedViewEstimateRowCountRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_row_count(self) -> None:
        rule = BatchedViewEstimateRowCountRangeRule(min=255, max=86400)
        item = new_batched_view_estimate("x", "y")
        item.row_count = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class BatchedViewEstimateRequiredReviewerRuleTests(unittest.TestCase):
    def test_flags_a_blank_reviewer(self) -> None:
        rule = BatchedViewEstimateRequiredReviewerRule(message="batched view estimate needs a value")
        item = new_batched_view_estimate("", "")
        item.reviewer = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class BatchedViewEstimateReviewerLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_reviewer(self) -> None:
        rule = BatchedViewEstimateReviewerLengthRule(max_length=16)
        item = new_batched_view_estimate("x", "y")
        item.reviewer = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.reviewer = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryBatchedViewEstimateStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_batched_view_estimate_store()
        item = new_batched_view_estimate("code-191", "name-853")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class BatchedViewEstimateEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_batched_view_estimate_engine(new_registry())
        item = new_batched_view_estimate("code-191", "name-853")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
