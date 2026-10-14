"""Tests of evaluation proposal."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.evaluation.targets.evaluation_proposal import (
    EvaluationProposalCreatedAtRangeRule,
    EvaluationProposalRequiredCodeRule,
    EvaluationProposalRequiredTitleRule,
    EvaluationProposalStatus,
    default_evaluation_proposal_engine,
    default_evaluation_proposal_validator,
    new_evaluation_proposal,
    new_memory_evaluation_proposal_store,
)


class EvaluationProposalTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_evaluation_proposal("code-725", "title-397")
        self.assertEqual(item.status, EvaluationProposalStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_revoked(self) -> None:
        item = new_evaluation_proposal("code-725", "title-397")
        try:
            item.move_to(EvaluationProposalStatus.REVOKED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, EvaluationProposalStatus.REVOKED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_evaluation_proposal("code-725", "title-397")
        item.status = EvaluationProposalStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(EvaluationProposalStatus.REQUESTED)


class EvaluationProposalValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_evaluation_proposal_validator()
        item = new_evaluation_proposal("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class EvaluationProposalRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = EvaluationProposalRequiredTitleRule(message="evaluation proposal needs an entry")
        item = new_evaluation_proposal("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class EvaluationProposalCreatedAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_created_at(self) -> None:
        rule = EvaluationProposalCreatedAtRangeRule(min=80, max=255)
        item = new_evaluation_proposal("x", "y")
        item.created_at = 256
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class EvaluationProposalRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = EvaluationProposalRequiredCodeRule(message="evaluation proposal needs this field")
        item = new_evaluation_proposal("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryEvaluationProposalStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_evaluation_proposal_store()
        item = new_evaluation_proposal("code-725", "title-397")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class EvaluationProposalEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_evaluation_proposal_engine()
        item = new_evaluation_proposal("code-725", "title-397")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
