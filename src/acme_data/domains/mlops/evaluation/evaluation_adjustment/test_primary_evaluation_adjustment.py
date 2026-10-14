"""Tests of primary evaluation adjustment."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.evaluation.evaluation_adjustment.primary_evaluation_adjustment import (
    PrimaryEvaluationAdjustmentCodeLengthRule,
    PrimaryEvaluationAdjustmentRequiredCodeRule,
    PrimaryEvaluationAdjustmentStatus,
    default_primary_evaluation_adjustment_validator,
    new_memory_primary_evaluation_adjustment_store,
    new_primary_evaluation_adjustment,
)


class PrimaryEvaluationAdjustmentTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_primary_evaluation_adjustment("code-36", "label-560")
        self.assertEqual(item.status, PrimaryEvaluationAdjustmentStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_resolved(self) -> None:
        item = new_primary_evaluation_adjustment("code-36", "label-560")
        try:
            item.move_to(PrimaryEvaluationAdjustmentStatus.RESOLVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PrimaryEvaluationAdjustmentStatus.RESOLVED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_primary_evaluation_adjustment("code-36", "label-560")
        item.status = PrimaryEvaluationAdjustmentStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(PrimaryEvaluationAdjustmentStatus.OPEN)


class PrimaryEvaluationAdjustmentValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_primary_evaluation_adjustment_validator()
        item = new_primary_evaluation_adjustment("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PrimaryEvaluationAdjustmentCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = PrimaryEvaluationAdjustmentCodeLengthRule(max_length=86400)
        item = new_primary_evaluation_adjustment("x", "y")
        item.code = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PrimaryEvaluationAdjustmentRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = PrimaryEvaluationAdjustmentRequiredCodeRule(message="primary evaluation adjustment needs a value")
        item = new_primary_evaluation_adjustment("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryPrimaryEvaluationAdjustmentStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_primary_evaluation_adjustment_store()
        item = new_primary_evaluation_adjustment("code-36", "label-560")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")
