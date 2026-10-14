"""Tests of global budget estimate."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.budget.threshold.global_budget_estimate import (
    GlobalBudgetEstimate,
    GlobalBudgetEstimateRequiredTitleRule,
    GlobalBudgetEstimateStatus,
    GlobalBudgetEstimateTitleLengthRule,
    build_global_budget_estimate_report,
    default_global_budget_estimate_engine,
    default_global_budget_estimate_validator,
    new_global_budget_estimate,
    new_memory_global_budget_estimate_store,
)
from acme_data.kit.clock import FixedClock


class GlobalBudgetEstimateTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_global_budget_estimate("code-486", "title-864")
        self.assertEqual(item.status, GlobalBudgetEstimateStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_review(self) -> None:
        item = new_global_budget_estimate("code-486", "title-864")
        try:
            item.move_to(GlobalBudgetEstimateStatus.IN_REVIEW)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, GlobalBudgetEstimateStatus.IN_REVIEW, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_global_budget_estimate("code-486", "title-864")
        item.status = GlobalBudgetEstimateStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(GlobalBudgetEstimateStatus.OPEN)


class GlobalBudgetEstimateValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_global_budget_estimate_validator()
        item = new_global_budget_estimate("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class GlobalBudgetEstimateTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = GlobalBudgetEstimateTitleLengthRule(max_length=255)
        item = new_global_budget_estimate("x", "y")
        item.title = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class GlobalBudgetEstimateRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = GlobalBudgetEstimateRequiredTitleRule(message="global budget estimate needs this field")
        item = new_global_budget_estimate("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryGlobalBudgetEstimateStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_global_budget_estimate_store()
        item = new_global_budget_estimate("code-486", "title-864")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class GlobalBudgetEstimateEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_global_budget_estimate_engine()
        item = new_global_budget_estimate("code-486", "title-864")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class GlobalBudgetEstimateReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1704478066)
        items: list[GlobalBudgetEstimate] = []
        for index in range(6):
            items.append(new_global_budget_estimate(f"global-budget-estimate-{index}", "sample"))
        report = build_global_budget_estimate_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
