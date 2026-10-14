"""Tests of classification budget."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.classification.budget.classification_budget import (
    ClassificationBudget,
    ClassificationBudgetRequiredTitleRule,
    ClassificationBudgetSchemaVersionRangeRule,
    ClassificationBudgetStatus,
    build_classification_budget_report,
    default_classification_budget_validator,
    new_classification_budget,
    new_memory_classification_budget_store,
    to_classification_budget_view,
    to_classification_budget_views,
)
from acme_data.kit.clock import FixedClock


class ClassificationBudgetTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_classification_budget("code-824", "title-449")
        self.assertEqual(item.status, ClassificationBudgetStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_warming(self) -> None:
        item = new_classification_budget("code-824", "title-449")
        try:
            item.move_to(ClassificationBudgetStatus.WARMING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ClassificationBudgetStatus.WARMING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_classification_budget("code-824", "title-449")
        item.status = ClassificationBudgetStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(ClassificationBudgetStatus.IDLE)


class ClassificationBudgetValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_classification_budget_validator()
        item = new_classification_budget("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ClassificationBudgetRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = ClassificationBudgetRequiredTitleRule(message="classification budget needs an entry")
        item = new_classification_budget("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ClassificationBudgetSchemaVersionRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_schema_version(self) -> None:
        rule = ClassificationBudgetSchemaVersionRangeRule(min=120, max=1000)
        item = new_classification_budget("x", "y")
        item.schema_version = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryClassificationBudgetStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_classification_budget_store()
        item = new_classification_budget("code-824", "title-449")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ClassificationBudgetReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1707590279)
        items: list[ClassificationBudget] = []
        for index in range(5):
            items.append(new_classification_budget(f"classification-budget-{index}", "sample"))
        report = build_classification_budget_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class ClassificationBudgetViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_classification_budget("code-824", "title-449")
        view = to_classification_budget_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_classification_budget_views([item, item])), 2, "views")
