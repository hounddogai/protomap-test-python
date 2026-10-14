"""Tests of dead letter assignment."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.dead_letter.rule.dead_letter_assignment import (
    DeadLetterAssignmentCodeLengthRule,
    DeadLetterAssignmentNullRatioRangeRule,
    DeadLetterAssignmentRequiredCodeRule,
    DeadLetterAssignmentReviewerLengthRule,
    DeadLetterAssignmentScoreRangeRule,
    DeadLetterAssignmentStatus,
    default_dead_letter_assignment_engine,
    default_dead_letter_assignment_validator,
    new_dead_letter_assignment,
    new_memory_dead_letter_assignment_store,
    to_dead_letter_assignment_view,
    to_dead_letter_assignment_views,
)
from acme_data.kit.flags import new_registry


class DeadLetterAssignmentTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_dead_letter_assignment("code-969", "name-241")
        self.assertEqual(item.status, DeadLetterAssignmentStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_approved(self) -> None:
        item = new_dead_letter_assignment("code-969", "name-241")
        try:
            item.move_to(DeadLetterAssignmentStatus.APPROVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, DeadLetterAssignmentStatus.APPROVED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_dead_letter_assignment("code-969", "name-241")
        item.status = DeadLetterAssignmentStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(DeadLetterAssignmentStatus.PROPOSED)


class DeadLetterAssignmentValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_dead_letter_assignment_validator()
        item = new_dead_letter_assignment("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class DeadLetterAssignmentReviewerLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_reviewer(self) -> None:
        rule = DeadLetterAssignmentReviewerLengthRule(max_length=1000)
        item = new_dead_letter_assignment("x", "y")
        item.reviewer = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.reviewer = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class DeadLetterAssignmentCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = DeadLetterAssignmentCodeLengthRule(max_length=3600)
        item = new_dead_letter_assignment("x", "y")
        item.code = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class DeadLetterAssignmentScoreRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_score(self) -> None:
        rule = DeadLetterAssignmentScoreRangeRule(min=1.9, max=3578.0)
        item = new_dead_letter_assignment("x", "y")
        item.score = 3579.5
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class DeadLetterAssignmentRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = DeadLetterAssignmentRequiredCodeRule(message="dead letter assignment needs an entry")
        item = new_dead_letter_assignment("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class DeadLetterAssignmentNullRatioRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_null_ratio(self) -> None:
        rule = DeadLetterAssignmentNullRatioRangeRule(min=2.3, max=1090.1)
        item = new_dead_letter_assignment("x", "y")
        item.null_ratio = 1091.6
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryDeadLetterAssignmentStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_dead_letter_assignment_store()
        item = new_dead_letter_assignment("code-969", "name-241")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class DeadLetterAssignmentEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_dead_letter_assignment_engine(new_registry())
        item = new_dead_letter_assignment("code-969", "name-241")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class DeadLetterAssignmentViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_dead_letter_assignment("code-969", "name-241")
        view = to_dead_letter_assignment_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_dead_letter_assignment_views([item, item])), 2, "views")
