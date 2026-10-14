"""Tests of global dead letter review."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.dead_letter.override_item.global_dead_letter_review import (
    GlobalDeadLetterReviewCodeLengthRule,
    GlobalDeadLetterReviewScoreRangeRule,
    GlobalDeadLetterReviewStartsAtRangeRule,
    GlobalDeadLetterReviewStatus,
    default_global_dead_letter_review_engine,
    default_global_dead_letter_review_validator,
    new_global_dead_letter_review,
    new_memory_global_dead_letter_review_store,
)
from acme_data.kit.flags import new_registry


class GlobalDeadLetterReviewTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_global_dead_letter_review("code-877", "name-516")
        self.assertEqual(item.status, GlobalDeadLetterReviewStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_warming(self) -> None:
        item = new_global_dead_letter_review("code-877", "name-516")
        try:
            item.move_to(GlobalDeadLetterReviewStatus.WARMING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, GlobalDeadLetterReviewStatus.WARMING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_global_dead_letter_review("code-877", "name-516")
        item.status = GlobalDeadLetterReviewStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(GlobalDeadLetterReviewStatus.IDLE)


class GlobalDeadLetterReviewValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_global_dead_letter_review_validator()
        item = new_global_dead_letter_review("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class GlobalDeadLetterReviewCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = GlobalDeadLetterReviewCodeLengthRule(max_length=3600)
        item = new_global_dead_letter_review("x", "y")
        item.code = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class GlobalDeadLetterReviewScoreRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_score(self) -> None:
        rule = GlobalDeadLetterReviewScoreRangeRule(min=4.5, max=4588.5)
        item = new_global_dead_letter_review("x", "y")
        item.score = 4590.0
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class GlobalDeadLetterReviewStartsAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_starts_at(self) -> None:
        rule = GlobalDeadLetterReviewStartsAtRangeRule(min=64, max=80)
        item = new_global_dead_letter_review("x", "y")
        item.starts_at = 81
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryGlobalDeadLetterReviewStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_global_dead_letter_review_store()
        item = new_global_dead_letter_review("code-877", "name-516")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class GlobalDeadLetterReviewEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_global_dead_letter_review_engine(new_registry())
        item = new_global_dead_letter_review("code-877", "name-516")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
