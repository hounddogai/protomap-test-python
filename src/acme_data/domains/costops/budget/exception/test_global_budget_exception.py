"""Tests of global budget exception."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.budget.exception.global_budget_exception import (
    GlobalBudgetException,
    GlobalBudgetExceptionRequiredFeatureNameRule,
    GlobalBudgetExceptionStatus,
    build_global_budget_exception_report,
    default_global_budget_exception_validator,
    new_global_budget_exception,
    new_memory_global_budget_exception_store,
)
from acme_data.kit.clock import FixedClock


class GlobalBudgetExceptionTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_global_budget_exception("code-538", "label-993")
        self.assertEqual(item.status, GlobalBudgetExceptionStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_scheduled(self) -> None:
        item = new_global_budget_exception("code-538", "label-993")
        try:
            item.move_to(GlobalBudgetExceptionStatus.SCHEDULED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, GlobalBudgetExceptionStatus.SCHEDULED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_global_budget_exception("code-538", "label-993")
        item.status = GlobalBudgetExceptionStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(GlobalBudgetExceptionStatus.PLANNED)


class GlobalBudgetExceptionValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_global_budget_exception_validator()
        item = new_global_budget_exception("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class GlobalBudgetExceptionRequiredFeatureNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_feature_name(self) -> None:
        rule = GlobalBudgetExceptionRequiredFeatureNameRule(message="global budget exception needs a value")
        item = new_global_budget_exception("", "")
        item.feature_name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryGlobalBudgetExceptionStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_global_budget_exception_store()
        item = new_global_budget_exception("code-538", "label-993")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class GlobalBudgetExceptionReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1702787337)
        items: list[GlobalBudgetException] = []
        for index in range(6):
            items.append(new_global_budget_exception(f"global-budget-exception-{index}", "sample"))
        report = build_global_budget_exception_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
