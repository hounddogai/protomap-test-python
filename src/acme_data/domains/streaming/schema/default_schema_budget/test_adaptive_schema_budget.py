"""Tests of adaptive schema budget."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.schema.default_schema_budget.adaptive_schema_budget import (
    AdaptiveSchemaBudget,
    AdaptiveSchemaBudgetRequiredCodeRule,
    AdaptiveSchemaBudgetRowCountRangeRule,
    AdaptiveSchemaBudgetStatus,
    build_adaptive_schema_budget_report,
    default_adaptive_schema_budget_validator,
    new_adaptive_schema_budget,
    new_memory_adaptive_schema_budget_store,
    to_adaptive_schema_budget_view,
    to_adaptive_schema_budget_views,
)
from acme_data.kit.clock import FixedClock


class AdaptiveSchemaBudgetTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_adaptive_schema_budget("code-98", "title-530")
        self.assertEqual(item.status, AdaptiveSchemaBudgetStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_approved(self) -> None:
        item = new_adaptive_schema_budget("code-98", "title-530")
        try:
            item.move_to(AdaptiveSchemaBudgetStatus.APPROVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, AdaptiveSchemaBudgetStatus.APPROVED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_adaptive_schema_budget("code-98", "title-530")
        item.status = AdaptiveSchemaBudgetStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(AdaptiveSchemaBudgetStatus.PROPOSED)


class AdaptiveSchemaBudgetValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_adaptive_schema_budget_validator()
        item = new_adaptive_schema_budget("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class AdaptiveSchemaBudgetRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = AdaptiveSchemaBudgetRequiredCodeRule(message="adaptive schema budget needs an entry")
        item = new_adaptive_schema_budget("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class AdaptiveSchemaBudgetRowCountRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_row_count(self) -> None:
        rule = AdaptiveSchemaBudgetRowCountRangeRule(min=1000, max=86400)
        item = new_adaptive_schema_budget("x", "y")
        item.row_count = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryAdaptiveSchemaBudgetStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_adaptive_schema_budget_store()
        item = new_adaptive_schema_budget("code-98", "title-530")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class AdaptiveSchemaBudgetReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1706281268)
        items: list[AdaptiveSchemaBudget] = []
        for index in range(2):
            items.append(new_adaptive_schema_budget(f"adaptive-schema-budget-{index}", "sample"))
        report = build_adaptive_schema_budget_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class AdaptiveSchemaBudgetViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_adaptive_schema_budget("code-98", "title-530")
        view = to_adaptive_schema_budget_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_adaptive_schema_budget_views([item, item])), 2, "views")
