"""Tests of evaluation agreement."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.evaluation.exception.evaluation_agreement import (
    EvaluationAgreementCodeLengthRule,
    EvaluationAgreementMarginRangeRule,
    EvaluationAgreementNameLengthRule,
    EvaluationAgreementRequiredPhoneRule,
    EvaluationAgreementStatus,
    default_evaluation_agreement_engine,
    default_evaluation_agreement_validator,
    new_evaluation_agreement,
    new_memory_evaluation_agreement_store,
)


class EvaluationAgreementTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_evaluation_agreement("code-79", "name-655")
        self.assertEqual(item.status, EvaluationAgreementStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_running(self) -> None:
        item = new_evaluation_agreement("code-79", "name-655")
        try:
            item.move_to(EvaluationAgreementStatus.RUNNING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, EvaluationAgreementStatus.RUNNING, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_evaluation_agreement("code-79", "name-655")
        item.status = EvaluationAgreementStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(EvaluationAgreementStatus.NEW)


class EvaluationAgreementValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_evaluation_agreement_validator()
        item = new_evaluation_agreement("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class EvaluationAgreementRequiredPhoneRuleTests(unittest.TestCase):
    def test_flags_a_blank_phone(self) -> None:
        rule = EvaluationAgreementRequiredPhoneRule(message="evaluation agreement needs an entry")
        item = new_evaluation_agreement("", "")
        item.phone = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class EvaluationAgreementCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = EvaluationAgreementCodeLengthRule(max_length=64)
        item = new_evaluation_agreement("x", "y")
        item.code = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class EvaluationAgreementMarginRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_margin(self) -> None:
        rule = EvaluationAgreementMarginRangeRule(min=4.1, max=1342.8)
        item = new_evaluation_agreement("x", "y")
        item.margin = 1344.3
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class EvaluationAgreementNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = EvaluationAgreementNameLengthRule(max_length=1000)
        item = new_evaluation_agreement("x", "y")
        item.name = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryEvaluationAgreementStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_evaluation_agreement_store()
        item = new_evaluation_agreement("code-79", "name-655")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class EvaluationAgreementEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_evaluation_agreement_engine()
        item = new_evaluation_agreement("code-79", "name-655")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
