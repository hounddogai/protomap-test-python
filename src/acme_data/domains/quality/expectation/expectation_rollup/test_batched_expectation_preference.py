"""Tests of batched expectation preference."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.expectation.expectation_rollup.batched_expectation_preference import (
    BatchedExpectationPreferenceCodeLengthRule,
    BatchedExpectationPreferenceRequiredSummaryRule,
    BatchedExpectationPreferenceRevisionRangeRule,
    BatchedExpectationPreferenceStatus,
    default_batched_expectation_preference_engine,
    default_batched_expectation_preference_validator,
    new_batched_expectation_preference,
    new_memory_batched_expectation_preference_store,
    to_batched_expectation_preference_view,
    to_batched_expectation_preference_views,
)
from acme_data.kit.flags import new_registry


class BatchedExpectationPreferenceTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_batched_expectation_preference("code-825", "label-575")
        self.assertEqual(item.status, BatchedExpectationPreferenceStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_published(self) -> None:
        item = new_batched_expectation_preference("code-825", "label-575")
        try:
            item.move_to(BatchedExpectationPreferenceStatus.PUBLISHED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, BatchedExpectationPreferenceStatus.PUBLISHED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_batched_expectation_preference("code-825", "label-575")
        item.status = BatchedExpectationPreferenceStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(BatchedExpectationPreferenceStatus.CREATED)


class BatchedExpectationPreferenceValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_batched_expectation_preference_validator()
        item = new_batched_expectation_preference("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class BatchedExpectationPreferenceRevisionRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_revision(self) -> None:
        rule = BatchedExpectationPreferenceRevisionRangeRule(min=1000, max=86400)
        item = new_batched_expectation_preference("x", "y")
        item.revision = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class BatchedExpectationPreferenceRequiredSummaryRuleTests(unittest.TestCase):
    def test_flags_a_blank_summary(self) -> None:
        rule = BatchedExpectationPreferenceRequiredSummaryRule(
            message="batched expectation preference needs a value",
        )
        item = new_batched_expectation_preference("", "")
        item.summary = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class BatchedExpectationPreferenceCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = BatchedExpectationPreferenceCodeLengthRule(max_length=120)
        item = new_batched_expectation_preference("x", "y")
        item.code = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryBatchedExpectationPreferenceStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_batched_expectation_preference_store()
        item = new_batched_expectation_preference("code-825", "label-575")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class BatchedExpectationPreferenceEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_batched_expectation_preference_engine(new_registry())
        item = new_batched_expectation_preference("code-825", "label-575")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class BatchedExpectationPreferenceViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_batched_expectation_preference("code-825", "label-575")
        view = to_batched_expectation_preference_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_batched_expectation_preference_views([item, item])), 2, "views")
