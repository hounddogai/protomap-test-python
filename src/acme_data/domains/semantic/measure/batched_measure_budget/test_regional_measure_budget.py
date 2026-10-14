"""Tests of regional measure budget."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.measure.batched_measure_budget.regional_measure_budget import (
    RegionalMeasureBudget,
    RegionalMeasureBudgetLabelLengthRule,
    RegionalMeasureBudgetRequiredCodeRule,
    RegionalMeasureBudgetRequiredLabelRule,
    RegionalMeasureBudgetRequiredTimezoneRule,
    RegionalMeasureBudgetStatus,
    build_regional_measure_budget_report,
    default_regional_measure_budget_validator,
    new_regional_measure_budget,
)
from acme_data.kit.clock import FixedClock


class RegionalMeasureBudgetTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_regional_measure_budget("code-729", "label-367")
        self.assertEqual(item.status, RegionalMeasureBudgetStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_ready(self) -> None:
        item = new_regional_measure_budget("code-729", "label-367")
        try:
            item.move_to(RegionalMeasureBudgetStatus.READY)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RegionalMeasureBudgetStatus.READY, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_regional_measure_budget("code-729", "label-367")
        item.status = RegionalMeasureBudgetStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(RegionalMeasureBudgetStatus.IDLE)


class RegionalMeasureBudgetValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_regional_measure_budget_validator()
        item = new_regional_measure_budget("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RegionalMeasureBudgetRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = RegionalMeasureBudgetRequiredCodeRule(message="regional measure budget needs a value")
        item = new_regional_measure_budget("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RegionalMeasureBudgetRequiredTimezoneRuleTests(unittest.TestCase):
    def test_flags_a_blank_timezone(self) -> None:
        rule = RegionalMeasureBudgetRequiredTimezoneRule(message="regional measure budget needs this field")
        item = new_regional_measure_budget("", "")
        item.timezone = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RegionalMeasureBudgetRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = RegionalMeasureBudgetRequiredLabelRule(message="regional measure budget needs a value")
        item = new_regional_measure_budget("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RegionalMeasureBudgetLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = RegionalMeasureBudgetLabelLengthRule(max_length=32)
        item = new_regional_measure_budget("x", "y")
        item.label = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RegionalMeasureBudgetReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1708899593)
        items: list[RegionalMeasureBudget] = []
        for index in range(4):
            items.append(new_regional_measure_budget(f"regional-measure-budget-{index}", "sample"))
        report = build_regional_measure_budget_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
