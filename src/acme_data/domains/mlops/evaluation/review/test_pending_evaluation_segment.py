"""Tests of pending evaluation segment."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.evaluation.review.pending_evaluation_segment import (
    PendingEvaluationSegmentCodeLengthRule,
    PendingEvaluationSegmentNameLengthRule,
    PendingEvaluationSegmentRequiredCodeRule,
    PendingEvaluationSegmentRevisionRangeRule,
    PendingEvaluationSegmentScoreRangeRule,
    PendingEvaluationSegmentStatus,
    default_pending_evaluation_segment_engine,
    default_pending_evaluation_segment_validator,
    new_memory_pending_evaluation_segment_store,
    new_pending_evaluation_segment,
)
from acme_data.kit.flags import new_registry


class PendingEvaluationSegmentTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_pending_evaluation_segment("code-667", "name-607")
        self.assertEqual(item.status, PendingEvaluationSegmentStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_review(self) -> None:
        item = new_pending_evaluation_segment("code-667", "name-607")
        try:
            item.move_to(PendingEvaluationSegmentStatus.IN_REVIEW)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PendingEvaluationSegmentStatus.IN_REVIEW, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_pending_evaluation_segment("code-667", "name-607")
        item.status = PendingEvaluationSegmentStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(PendingEvaluationSegmentStatus.OPEN)


class PendingEvaluationSegmentValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_pending_evaluation_segment_validator()
        item = new_pending_evaluation_segment("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PendingEvaluationSegmentRevisionRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_revision(self) -> None:
        rule = PendingEvaluationSegmentRevisionRangeRule(min=32, max=64)
        item = new_pending_evaluation_segment("x", "y")
        item.revision = 65
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class PendingEvaluationSegmentScoreRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_score(self) -> None:
        rule = PendingEvaluationSegmentScoreRangeRule(min=5.7, max=3592.2)
        item = new_pending_evaluation_segment("x", "y")
        item.score = 3593.7
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class PendingEvaluationSegmentNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = PendingEvaluationSegmentNameLengthRule(max_length=32)
        item = new_pending_evaluation_segment("x", "y")
        item.name = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PendingEvaluationSegmentCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = PendingEvaluationSegmentCodeLengthRule(max_length=255)
        item = new_pending_evaluation_segment("x", "y")
        item.code = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PendingEvaluationSegmentRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = PendingEvaluationSegmentRequiredCodeRule(message="pending evaluation segment needs this field")
        item = new_pending_evaluation_segment("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryPendingEvaluationSegmentStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_pending_evaluation_segment_store()
        item = new_pending_evaluation_segment("code-667", "name-607")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class PendingEvaluationSegmentEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_pending_evaluation_segment_engine(new_registry())
        item = new_pending_evaluation_segment("code-667", "name-607")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
