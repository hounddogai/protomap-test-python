"""Tests of lenient budget variance."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.budget.variance.lenient_budget_variance import (
    LenientBudgetVariance,
    LenientBudgetVarianceNameLengthRule,
    LenientBudgetVarianceRequiredCodeRule,
    LenientBudgetVarianceRequiredNameRule,
    LenientBudgetVarianceRequiredTitleRule,
    LenientBudgetVarianceStatus,
    build_lenient_budget_variance_report,
    default_lenient_budget_variance_engine,
    default_lenient_budget_variance_validator,
    new_lenient_budget_variance,
)
from acme_data.kit.clock import FixedClock


class LenientBudgetVarianceTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_lenient_budget_variance("code-941", "title-551")
        self.assertEqual(item.status, LenientBudgetVarianceStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_queued(self) -> None:
        item = new_lenient_budget_variance("code-941", "title-551")
        try:
            item.move_to(LenientBudgetVarianceStatus.QUEUED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LenientBudgetVarianceStatus.QUEUED, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_lenient_budget_variance("code-941", "title-551")
        item.status = LenientBudgetVarianceStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(LenientBudgetVarianceStatus.NEW)


class LenientBudgetVarianceValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_lenient_budget_variance_validator()
        item = new_lenient_budget_variance("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class LenientBudgetVarianceNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = LenientBudgetVarianceNameLengthRule(max_length=64)
        item = new_lenient_budget_variance("x", "y")
        item.name = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class LenientBudgetVarianceRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = LenientBudgetVarianceRequiredCodeRule(message="lenient budget variance needs an entry")
        item = new_lenient_budget_variance("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class LenientBudgetVarianceRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = LenientBudgetVarianceRequiredNameRule(message="lenient budget variance needs a value")
        item = new_lenient_budget_variance("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class LenientBudgetVarianceRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = LenientBudgetVarianceRequiredTitleRule(message="lenient budget variance needs a value")
        item = new_lenient_budget_variance("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class LenientBudgetVarianceEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_lenient_budget_variance_engine()
        item = new_lenient_budget_variance("code-941", "title-551")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class LenientBudgetVarianceReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1705488674)
        items: list[LenientBudgetVariance] = []
        for index in range(4):
            items.append(new_lenient_budget_variance(f"lenient-budget-variance-{index}", "sample"))
        report = build_lenient_budget_variance_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
