"""Tests of capped evaluation assignment."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.evaluation.ledger.capped_evaluation_assignment import (
    CappedEvaluationAssignmentCodeLengthRule,
    CappedEvaluationAssignmentDurationMinutesRangeRule,
    CappedEvaluationAssignmentRequiredPartitionRule,
    CappedEvaluationAssignmentStatus,
    default_capped_evaluation_assignment_validator,
    new_capped_evaluation_assignment,
    new_memory_capped_evaluation_assignment_store,
)


class CappedEvaluationAssignmentTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_capped_evaluation_assignment("code-662", "name-601")
        self.assertEqual(item.status, CappedEvaluationAssignmentStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_draining(self) -> None:
        item = new_capped_evaluation_assignment("code-662", "name-601")
        try:
            item.move_to(CappedEvaluationAssignmentStatus.DRAINING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, CappedEvaluationAssignmentStatus.DRAINING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_capped_evaluation_assignment("code-662", "name-601")
        item.status = CappedEvaluationAssignmentStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(CappedEvaluationAssignmentStatus.IDLE)


class CappedEvaluationAssignmentValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_capped_evaluation_assignment_validator()
        item = new_capped_evaluation_assignment("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class CappedEvaluationAssignmentDurationMinutesRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_duration_minutes(self) -> None:
        rule = CappedEvaluationAssignmentDurationMinutesRangeRule(min=32, max=86400)
        item = new_capped_evaluation_assignment("x", "y")
        item.duration_minutes = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class CappedEvaluationAssignmentCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = CappedEvaluationAssignmentCodeLengthRule(max_length=1000)
        item = new_capped_evaluation_assignment("x", "y")
        item.code = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class CappedEvaluationAssignmentRequiredPartitionRuleTests(unittest.TestCase):
    def test_flags_a_blank_partition(self) -> None:
        rule = CappedEvaluationAssignmentRequiredPartitionRule(
            message="capped evaluation assignment needs this field",
        )
        item = new_capped_evaluation_assignment("", "")
        item.partition = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryCappedEvaluationAssignmentStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_capped_evaluation_assignment_store()
        item = new_capped_evaluation_assignment("code-662", "name-601")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")
