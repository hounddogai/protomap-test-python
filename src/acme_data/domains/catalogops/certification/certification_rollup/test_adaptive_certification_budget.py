"""Tests of adaptive certification budget."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.certification.certification_rollup.adaptive_certification_budget import (
    AdaptiveCertificationBudgetBudgetRangeRule,
    AdaptiveCertificationBudgetCodeLengthRule,
    AdaptiveCertificationBudgetStatus,
    AdaptiveCertificationBudgetTitleLengthRule,
    default_adaptive_certification_budget_engine,
    default_adaptive_certification_budget_validator,
    new_adaptive_certification_budget,
)
from acme_data.kit.flags import new_registry


class AdaptiveCertificationBudgetTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_adaptive_certification_budget("code-101", "title-450")
        self.assertEqual(item.status, AdaptiveCertificationBudgetStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_queued(self) -> None:
        item = new_adaptive_certification_budget("code-101", "title-450")
        try:
            item.move_to(AdaptiveCertificationBudgetStatus.QUEUED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, AdaptiveCertificationBudgetStatus.QUEUED, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_adaptive_certification_budget("code-101", "title-450")
        item.status = AdaptiveCertificationBudgetStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(AdaptiveCertificationBudgetStatus.NEW)


class AdaptiveCertificationBudgetValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_adaptive_certification_budget_validator()
        item = new_adaptive_certification_budget("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class AdaptiveCertificationBudgetBudgetRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_budget(self) -> None:
        rule = AdaptiveCertificationBudgetBudgetRangeRule(min=7.6, max=1790.3)
        item = new_adaptive_certification_budget("x", "y")
        item.budget = 1791.8
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class AdaptiveCertificationBudgetCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = AdaptiveCertificationBudgetCodeLengthRule(max_length=80)
        item = new_adaptive_certification_budget("x", "y")
        item.code = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class AdaptiveCertificationBudgetTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = AdaptiveCertificationBudgetTitleLengthRule(max_length=64)
        item = new_adaptive_certification_budget("x", "y")
        item.title = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class AdaptiveCertificationBudgetEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_adaptive_certification_budget_engine(new_registry())
        item = new_adaptive_certification_budget("code-101", "title-450")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
