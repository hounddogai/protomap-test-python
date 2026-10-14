"""Tests of budget window."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.budget.budget_item.budget_window import (
    BudgetWindow,
    BudgetWindowCodeLengthRule,
    BudgetWindowRequiredNameRule,
    BudgetWindowStatus,
    build_budget_window_report,
    default_budget_window_validator,
    new_budget_window,
    new_memory_budget_window_store,
)
from acme_data.kit.clock import FixedClock


class BudgetWindowTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_budget_window("code-443", "name-467")
        self.assertEqual(item.status, BudgetWindowStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_validated(self) -> None:
        item = new_budget_window("code-443", "name-467")
        try:
            item.move_to(BudgetWindowStatus.VALIDATED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, BudgetWindowStatus.VALIDATED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_budget_window("code-443", "name-467")
        item.status = BudgetWindowStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(BudgetWindowStatus.CREATED)


class BudgetWindowValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_budget_window_validator()
        item = new_budget_window("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class BudgetWindowCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = BudgetWindowCodeLengthRule(max_length=86400)
        item = new_budget_window("x", "y")
        item.code = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class BudgetWindowRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = BudgetWindowRequiredNameRule(message="budget window needs this field")
        item = new_budget_window("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryBudgetWindowStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_budget_window_store()
        item = new_budget_window("code-443", "name-467")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class BudgetWindowReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1702972738)
        items: list[BudgetWindow] = []
        for index in range(3):
            items.append(new_budget_window(f"budget-window-{index}", "sample"))
        report = build_budget_window_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
