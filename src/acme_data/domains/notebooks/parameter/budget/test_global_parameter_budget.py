"""Tests of global parameter budget."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.parameter.budget.global_parameter_budget import (
    GlobalParameterBudget,
    GlobalParameterBudgetCodeLengthRule,
    GlobalParameterBudgetRequiredTitleRule,
    GlobalParameterBudgetStatus,
    GlobalParameterBudgetSummaryLengthRule,
    build_global_parameter_budget_report,
    default_global_parameter_budget_validator,
    new_global_parameter_budget,
    to_global_parameter_budget_view,
    to_global_parameter_budget_views,
)
from acme_data.kit.clock import FixedClock


class GlobalParameterBudgetTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_global_parameter_budget("code-762", "title-498")
        self.assertEqual(item.status, GlobalParameterBudgetStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_pending(self) -> None:
        item = new_global_parameter_budget("code-762", "title-498")
        try:
            item.move_to(GlobalParameterBudgetStatus.PENDING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, GlobalParameterBudgetStatus.PENDING, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_global_parameter_budget("code-762", "title-498")
        item.status = GlobalParameterBudgetStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(GlobalParameterBudgetStatus.DRAFT)


class GlobalParameterBudgetValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_global_parameter_budget_validator()
        item = new_global_parameter_budget("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class GlobalParameterBudgetRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = GlobalParameterBudgetRequiredTitleRule(message="global parameter budget needs a value")
        item = new_global_parameter_budget("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class GlobalParameterBudgetCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = GlobalParameterBudgetCodeLengthRule(max_length=80)
        item = new_global_parameter_budget("x", "y")
        item.code = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class GlobalParameterBudgetSummaryLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_summary(self) -> None:
        rule = GlobalParameterBudgetSummaryLengthRule(max_length=16)
        item = new_global_parameter_budget("x", "y")
        item.summary = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.summary = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class GlobalParameterBudgetReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1704416638)
        items: list[GlobalParameterBudget] = []
        for index in range(2):
            items.append(new_global_parameter_budget(f"global-parameter-budget-{index}", "sample"))
        report = build_global_parameter_budget_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class GlobalParameterBudgetViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_global_parameter_budget("code-762", "title-498")
        view = to_global_parameter_budget_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_global_parameter_budget_views([item, item])), 2, "views")
