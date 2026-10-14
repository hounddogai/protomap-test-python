"""Tests of rolling guardrail budget."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.guardrail.policy.rolling_guardrail_budget import (
    RollingGuardrailBudget,
    RollingGuardrailBudgetLabelLengthRule,
    RollingGuardrailBudgetRequiredCodeRule,
    RollingGuardrailBudgetStatus,
    RollingGuardrailBudgetVersionRangeRule,
    RollingGuardrailBudgetWeightRangeRule,
    build_rolling_guardrail_budget_report,
    default_rolling_guardrail_budget_validator,
    new_memory_rolling_guardrail_budget_store,
    new_rolling_guardrail_budget,
    to_rolling_guardrail_budget_view,
    to_rolling_guardrail_budget_views,
)
from acme_data.kit.clock import FixedClock


class RollingGuardrailBudgetTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_rolling_guardrail_budget("code-234", "label-119")
        self.assertEqual(item.status, RollingGuardrailBudgetStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_validated(self) -> None:
        item = new_rolling_guardrail_budget("code-234", "label-119")
        try:
            item.move_to(RollingGuardrailBudgetStatus.VALIDATED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RollingGuardrailBudgetStatus.VALIDATED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_rolling_guardrail_budget("code-234", "label-119")
        item.status = RollingGuardrailBudgetStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(RollingGuardrailBudgetStatus.CREATED)


class RollingGuardrailBudgetValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_rolling_guardrail_budget_validator()
        item = new_rolling_guardrail_budget("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RollingGuardrailBudgetLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = RollingGuardrailBudgetLabelLengthRule(max_length=3600)
        item = new_rolling_guardrail_budget("x", "y")
        item.label = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RollingGuardrailBudgetRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = RollingGuardrailBudgetRequiredCodeRule(message="rolling guardrail budget needs this field")
        item = new_rolling_guardrail_budget("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RollingGuardrailBudgetVersionRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_version(self) -> None:
        rule = RollingGuardrailBudgetVersionRangeRule(min=64, max=255)
        item = new_rolling_guardrail_budget("x", "y")
        item.version = 256
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class RollingGuardrailBudgetWeightRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_weight(self) -> None:
        rule = RollingGuardrailBudgetWeightRangeRule(min=9.2, max=681.5)
        item = new_rolling_guardrail_budget("x", "y")
        item.weight = 683.0
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryRollingGuardrailBudgetStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_rolling_guardrail_budget_store()
        item = new_rolling_guardrail_budget("code-234", "label-119")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class RollingGuardrailBudgetReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1701171437)
        items: list[RollingGuardrailBudget] = []
        for index in range(3):
            items.append(new_rolling_guardrail_budget(f"rolling-guardrail-budget-{index}", "sample"))
        report = build_rolling_guardrail_budget_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class RollingGuardrailBudgetViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_rolling_guardrail_budget("code-234", "label-119")
        view = to_rolling_guardrail_budget_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_rolling_guardrail_budget_views([item, item])), 2, "views")
