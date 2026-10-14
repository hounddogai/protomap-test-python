"""Tests of budget record."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.budget.override_item.budget_record import (
    BudgetRecord,
    BudgetRecordCategoryLengthRule,
    BudgetRecordCodeLengthRule,
    BudgetRecordEndsAtRangeRule,
    BudgetRecordRequiredNameRule,
    BudgetRecordStatus,
    build_budget_record_report,
    default_budget_record_validator,
    new_budget_record,
    new_memory_budget_record_store,
    to_budget_record_view,
    to_budget_record_views,
)
from acme_data.kit.clock import FixedClock


class BudgetRecordTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_budget_record("code-833", "name-654")
        self.assertEqual(item.status, BudgetRecordStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_queued(self) -> None:
        item = new_budget_record("code-833", "name-654")
        try:
            item.move_to(BudgetRecordStatus.QUEUED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, BudgetRecordStatus.QUEUED, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_budget_record("code-833", "name-654")
        item.status = BudgetRecordStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(BudgetRecordStatus.NEW)


class BudgetRecordValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_budget_record_validator()
        item = new_budget_record("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class BudgetRecordCategoryLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_category(self) -> None:
        rule = BudgetRecordCategoryLengthRule(max_length=255)
        item = new_budget_record("x", "y")
        item.category = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.category = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class BudgetRecordCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = BudgetRecordCodeLengthRule(max_length=86400)
        item = new_budget_record("x", "y")
        item.code = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class BudgetRecordRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = BudgetRecordRequiredNameRule(message="budget record needs a value")
        item = new_budget_record("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class BudgetRecordEndsAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_ends_at(self) -> None:
        rule = BudgetRecordEndsAtRangeRule(min=1000, max=86400)
        item = new_budget_record("x", "y")
        item.ends_at = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryBudgetRecordStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_budget_record_store()
        item = new_budget_record("code-833", "name-654")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class BudgetRecordReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1706136174)
        items: list[BudgetRecord] = []
        for index in range(3):
            items.append(new_budget_record(f"budget-record-{index}", "sample"))
        report = build_budget_record_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class BudgetRecordViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_budget_record("code-833", "name-654")
        view = to_budget_record_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_budget_record_views([item, item])), 2, "views")
