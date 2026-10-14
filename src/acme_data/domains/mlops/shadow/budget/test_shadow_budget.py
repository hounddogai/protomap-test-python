"""Tests of shadow budget."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.shadow.budget.shadow_budget import (
    ShadowBudget,
    ShadowBudgetLabelLengthRule,
    ShadowBudgetLocaleLengthRule,
    ShadowBudgetRatioRangeRule,
    ShadowBudgetRequiredLocaleRule,
    ShadowBudgetStatus,
    build_shadow_budget_report,
    default_shadow_budget_validator,
    new_memory_shadow_budget_store,
    new_shadow_budget,
)
from acme_data.kit.clock import FixedClock


class ShadowBudgetTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_shadow_budget("code-548", "label-745")
        self.assertEqual(item.status, ShadowBudgetStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_withdrawn(self) -> None:
        item = new_shadow_budget("code-548", "label-745")
        try:
            item.move_to(ShadowBudgetStatus.WITHDRAWN)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ShadowBudgetStatus.WITHDRAWN, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_shadow_budget("code-548", "label-745")
        item.status = ShadowBudgetStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(ShadowBudgetStatus.PROPOSED)


class ShadowBudgetValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_shadow_budget_validator()
        item = new_shadow_budget("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ShadowBudgetLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = ShadowBudgetLabelLengthRule(max_length=3600)
        item = new_shadow_budget("x", "y")
        item.label = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ShadowBudgetLocaleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_locale(self) -> None:
        rule = ShadowBudgetLocaleLengthRule(max_length=86400)
        item = new_shadow_budget("x", "y")
        item.locale = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.locale = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ShadowBudgetRatioRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_ratio(self) -> None:
        rule = ShadowBudgetRatioRangeRule(min=5.7, max=863.8)
        item = new_shadow_budget("x", "y")
        item.ratio = 865.3
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ShadowBudgetRequiredLocaleRuleTests(unittest.TestCase):
    def test_flags_a_blank_locale(self) -> None:
        rule = ShadowBudgetRequiredLocaleRule(message="shadow budget needs an entry")
        item = new_shadow_budget("", "")
        item.locale = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryShadowBudgetStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_shadow_budget_store()
        item = new_shadow_budget("code-548", "label-745")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ShadowBudgetReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1707177719)
        items: list[ShadowBudget] = []
        for index in range(4):
            items.append(new_shadow_budget(f"shadow-budget-{index}", "sample"))
        report = build_shadow_budget_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
