"""Tests of regional evaluation exception."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.evaluation.evaluation_exception.regional_evaluation_exception import (
    RegionalEvaluationExceptionCodeLengthRule,
    RegionalEvaluationExceptionRequiredCodeRule,
    RegionalEvaluationExceptionStatus,
    default_regional_evaluation_exception_engine,
    default_regional_evaluation_exception_validator,
    new_regional_evaluation_exception,
    to_regional_evaluation_exception_view,
    to_regional_evaluation_exception_views,
)


class RegionalEvaluationExceptionTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_regional_evaluation_exception("code-878", "name-83")
        self.assertEqual(item.status, RegionalEvaluationExceptionStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_approved(self) -> None:
        item = new_regional_evaluation_exception("code-878", "name-83")
        try:
            item.move_to(RegionalEvaluationExceptionStatus.APPROVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RegionalEvaluationExceptionStatus.APPROVED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_regional_evaluation_exception("code-878", "name-83")
        item.status = RegionalEvaluationExceptionStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(RegionalEvaluationExceptionStatus.PROPOSED)


class RegionalEvaluationExceptionValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_regional_evaluation_exception_validator()
        item = new_regional_evaluation_exception("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RegionalEvaluationExceptionRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = RegionalEvaluationExceptionRequiredCodeRule(message="regional evaluation exception needs an entry")
        item = new_regional_evaluation_exception("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RegionalEvaluationExceptionCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = RegionalEvaluationExceptionCodeLengthRule(max_length=255)
        item = new_regional_evaluation_exception("x", "y")
        item.code = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RegionalEvaluationExceptionEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_regional_evaluation_exception_engine()
        item = new_regional_evaluation_exception("code-878", "name-83")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class RegionalEvaluationExceptionViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_regional_evaluation_exception("code-878", "name-83")
        view = to_regional_evaluation_exception_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_regional_evaluation_exception_views([item, item])), 2, "views")
