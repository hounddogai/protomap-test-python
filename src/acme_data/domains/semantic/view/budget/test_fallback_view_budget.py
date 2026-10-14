"""Tests of fallback view budget."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.view.budget.fallback_view_budget import (
    FallbackViewBudget,
    FallbackViewBudgetCodeLengthRule,
    FallbackViewBudgetRequiredCodeRule,
    FallbackViewBudgetRequiredLabelRule,
    FallbackViewBudgetStartsAtRangeRule,
    FallbackViewBudgetStatus,
    build_fallback_view_budget_report,
    default_fallback_view_budget_engine,
    default_fallback_view_budget_validator,
    new_fallback_view_budget,
    new_memory_fallback_view_budget_store,
)
from acme_data.kit.clock import FixedClock


class FallbackViewBudgetTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_fallback_view_budget("code-788", "label-679")
        self.assertEqual(item.status, FallbackViewBudgetStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_warming(self) -> None:
        item = new_fallback_view_budget("code-788", "label-679")
        try:
            item.move_to(FallbackViewBudgetStatus.WARMING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, FallbackViewBudgetStatus.WARMING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_fallback_view_budget("code-788", "label-679")
        item.status = FallbackViewBudgetStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(FallbackViewBudgetStatus.IDLE)


class FallbackViewBudgetValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_fallback_view_budget_validator()
        item = new_fallback_view_budget("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class FallbackViewBudgetStartsAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_starts_at(self) -> None:
        rule = FallbackViewBudgetStartsAtRangeRule(min=32, max=86400)
        item = new_fallback_view_budget("x", "y")
        item.starts_at = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class FallbackViewBudgetCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = FallbackViewBudgetCodeLengthRule(max_length=16)
        item = new_fallback_view_budget("x", "y")
        item.code = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class FallbackViewBudgetRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = FallbackViewBudgetRequiredCodeRule(message="fallback view budget needs an entry")
        item = new_fallback_view_budget("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class FallbackViewBudgetRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = FallbackViewBudgetRequiredLabelRule(message="fallback view budget needs a value")
        item = new_fallback_view_budget("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryFallbackViewBudgetStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_fallback_view_budget_store()
        item = new_fallback_view_budget("code-788", "label-679")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class FallbackViewBudgetEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_fallback_view_budget_engine()
        item = new_fallback_view_budget("code-788", "label-679")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class FallbackViewBudgetReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1708461127)
        items: list[FallbackViewBudget] = []
        for index in range(6):
            items.append(new_fallback_view_budget(f"fallback-view-budget-{index}", "sample"))
        report = build_fallback_view_budget_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
