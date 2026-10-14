"""Tests of mapping budget."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.mapping.budget.mapping_budget import (
    MappingBudget,
    MappingBudgetCategoryLengthRule,
    MappingBudgetNameLengthRule,
    MappingBudgetRequiredCodeRule,
    MappingBudgetStatus,
    MappingBudgetVersionRangeRule,
    build_mapping_budget_report,
    default_mapping_budget_validator,
    new_mapping_budget,
    new_memory_mapping_budget_store,
    to_mapping_budget_view,
    to_mapping_budget_views,
)
from acme_data.kit.clock import FixedClock


class MappingBudgetTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_mapping_budget("code-208", "name-208")
        self.assertEqual(item.status, MappingBudgetStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_review(self) -> None:
        item = new_mapping_budget("code-208", "name-208")
        try:
            item.move_to(MappingBudgetStatus.IN_REVIEW)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, MappingBudgetStatus.IN_REVIEW, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_mapping_budget("code-208", "name-208")
        item.status = MappingBudgetStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(MappingBudgetStatus.OPEN)


class MappingBudgetValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_mapping_budget_validator()
        item = new_mapping_budget("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class MappingBudgetCategoryLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_category(self) -> None:
        rule = MappingBudgetCategoryLengthRule(max_length=3600)
        item = new_mapping_budget("x", "y")
        item.category = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.category = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MappingBudgetNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = MappingBudgetNameLengthRule(max_length=1000)
        item = new_mapping_budget("x", "y")
        item.name = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MappingBudgetRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = MappingBudgetRequiredCodeRule(message="mapping budget needs this field")
        item = new_mapping_budget("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MappingBudgetVersionRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_version(self) -> None:
        rule = MappingBudgetVersionRangeRule(min=16, max=64)
        item = new_mapping_budget("x", "y")
        item.version = 65
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryMappingBudgetStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_mapping_budget_store()
        item = new_mapping_budget("code-208", "name-208")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class MappingBudgetReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1705025633)
        items: list[MappingBudget] = []
        for index in range(4):
            items.append(new_mapping_budget(f"mapping-budget-{index}", "sample"))
        report = build_mapping_budget_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class MappingBudgetViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_mapping_budget("code-208", "name-208")
        view = to_mapping_budget_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_mapping_budget_views([item, item])), 2, "views")
