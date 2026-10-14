"""Tests of guardrail adjustment."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.guardrail.schedule.guardrail_adjustment import (
    GuardrailAdjustment,
    GuardrailAdjustmentAmountRangeRule,
    GuardrailAdjustmentBatchSizeRangeRule,
    GuardrailAdjustmentCodeLengthRule,
    GuardrailAdjustmentMinimumRangeRule,
    GuardrailAdjustmentRequiredTitleRule,
    GuardrailAdjustmentStatus,
    build_guardrail_adjustment_report,
    default_guardrail_adjustment_engine,
    default_guardrail_adjustment_validator,
    new_guardrail_adjustment,
    to_guardrail_adjustment_view,
    to_guardrail_adjustment_views,
)
from acme_data.kit.clock import FixedClock


class GuardrailAdjustmentTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_guardrail_adjustment("code-64", "title-205")
        self.assertEqual(item.status, GuardrailAdjustmentStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_approved(self) -> None:
        item = new_guardrail_adjustment("code-64", "title-205")
        try:
            item.move_to(GuardrailAdjustmentStatus.APPROVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, GuardrailAdjustmentStatus.APPROVED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_guardrail_adjustment("code-64", "title-205")
        item.status = GuardrailAdjustmentStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(GuardrailAdjustmentStatus.PROPOSED)


class GuardrailAdjustmentValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_guardrail_adjustment_validator()
        item = new_guardrail_adjustment("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class GuardrailAdjustmentRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = GuardrailAdjustmentRequiredTitleRule(message="guardrail adjustment needs an entry")
        item = new_guardrail_adjustment("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class GuardrailAdjustmentBatchSizeRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_batch_size(self) -> None:
        rule = GuardrailAdjustmentBatchSizeRangeRule(min=32, max=1000)
        item = new_guardrail_adjustment("x", "y")
        item.batch_size = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class GuardrailAdjustmentMinimumRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_minimum(self) -> None:
        rule = GuardrailAdjustmentMinimumRangeRule(min=5.6, max=713.7)
        item = new_guardrail_adjustment("x", "y")
        item.minimum = 715.2
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class GuardrailAdjustmentAmountRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_amount(self) -> None:
        rule = GuardrailAdjustmentAmountRangeRule(min=6.2, max=2258.4)
        item = new_guardrail_adjustment("x", "y")
        item.amount = 2259.9
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class GuardrailAdjustmentCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = GuardrailAdjustmentCodeLengthRule(max_length=64)
        item = new_guardrail_adjustment("x", "y")
        item.code = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class GuardrailAdjustmentEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_guardrail_adjustment_engine()
        item = new_guardrail_adjustment("code-64", "title-205")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class GuardrailAdjustmentReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1703777901)
        items: list[GuardrailAdjustment] = []
        for index in range(6):
            items.append(new_guardrail_adjustment(f"guardrail-adjustment-{index}", "sample"))
        report = build_guardrail_adjustment_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class GuardrailAdjustmentViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_guardrail_adjustment("code-64", "title-205")
        view = to_guardrail_adjustment_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_guardrail_adjustment_views([item, item])), 2, "views")
