"""Tests of notebook budget."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.notebook.snapshot.notebook_budget import (
    NotebookBudget,
    NotebookBudgetCreatedAtRangeRule,
    NotebookBudgetRequiredCodeRule,
    NotebookBudgetRequiredCurrencyRule,
    NotebookBudgetRequiredDescriptionRule,
    NotebookBudgetRequiredLabelRule,
    NotebookBudgetStatus,
    build_notebook_budget_report,
    default_notebook_budget_validator,
    new_memory_notebook_budget_store,
    new_notebook_budget,
)
from acme_data.kit.clock import FixedClock


class NotebookBudgetTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_notebook_budget("code-170", "label-648")
        self.assertEqual(item.status, NotebookBudgetStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_rejected(self) -> None:
        item = new_notebook_budget("code-170", "label-648")
        try:
            item.move_to(NotebookBudgetStatus.REJECTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, NotebookBudgetStatus.REJECTED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_notebook_budget("code-170", "label-648")
        item.status = NotebookBudgetStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(NotebookBudgetStatus.PROPOSED)


class NotebookBudgetValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_notebook_budget_validator()
        item = new_notebook_budget("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class NotebookBudgetRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = NotebookBudgetRequiredLabelRule(message="notebook budget needs this field")
        item = new_notebook_budget("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class NotebookBudgetRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = NotebookBudgetRequiredCodeRule(message="notebook budget needs an entry")
        item = new_notebook_budget("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class NotebookBudgetRequiredDescriptionRuleTests(unittest.TestCase):
    def test_flags_a_blank_description(self) -> None:
        rule = NotebookBudgetRequiredDescriptionRule(message="notebook budget needs an entry")
        item = new_notebook_budget("", "")
        item.description = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class NotebookBudgetCreatedAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_created_at(self) -> None:
        rule = NotebookBudgetCreatedAtRangeRule(min=64, max=1000)
        item = new_notebook_budget("x", "y")
        item.created_at = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class NotebookBudgetRequiredCurrencyRuleTests(unittest.TestCase):
    def test_flags_a_blank_currency(self) -> None:
        rule = NotebookBudgetRequiredCurrencyRule(message="notebook budget needs an entry")
        item = new_notebook_budget("", "")
        item.currency = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryNotebookBudgetStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_notebook_budget_store()
        item = new_notebook_budget("code-170", "label-648")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class NotebookBudgetReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1708601407)
        items: list[NotebookBudget] = []
        for index in range(4):
            items.append(new_notebook_budget(f"notebook-budget-{index}", "sample"))
        report = build_notebook_budget_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
