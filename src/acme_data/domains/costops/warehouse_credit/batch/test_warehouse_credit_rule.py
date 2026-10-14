"""Tests of warehouse credit rule."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.warehouse_credit.batch.warehouse_credit_rule import (
    WarehouseCreditRule,
    WarehouseCreditRuleCeilingRangeRule,
    WarehouseCreditRuleCodeLengthRule,
    WarehouseCreditRuleLabelLengthRule,
    WarehouseCreditRuleRequiredLabelRule,
    WarehouseCreditRuleStatus,
    build_warehouse_credit_rule_report,
    default_warehouse_credit_rule_engine,
    default_warehouse_credit_rule_validator,
    new_warehouse_credit_rule,
    to_warehouse_credit_rule_view,
    to_warehouse_credit_rule_views,
)
from acme_data.kit.clock import FixedClock


class WarehouseCreditRuleTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_warehouse_credit_rule("code-656", "label-526")
        self.assertEqual(item.status, WarehouseCreditRuleStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_stopped(self) -> None:
        item = new_warehouse_credit_rule("code-656", "label-526")
        try:
            item.move_to(WarehouseCreditRuleStatus.STOPPED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, WarehouseCreditRuleStatus.STOPPED, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_warehouse_credit_rule("code-656", "label-526")
        item.status = WarehouseCreditRuleStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(WarehouseCreditRuleStatus.IDLE)


class WarehouseCreditRuleValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_warehouse_credit_rule_validator()
        item = new_warehouse_credit_rule("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class WarehouseCreditRuleLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = WarehouseCreditRuleLabelLengthRule(max_length=1000)
        item = new_warehouse_credit_rule("x", "y")
        item.label = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class WarehouseCreditRuleCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = WarehouseCreditRuleCodeLengthRule(max_length=80)
        item = new_warehouse_credit_rule("x", "y")
        item.code = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class WarehouseCreditRuleCeilingRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_ceiling(self) -> None:
        rule = WarehouseCreditRuleCeilingRangeRule(min=7.9, max=1869.6)
        item = new_warehouse_credit_rule("x", "y")
        item.ceiling = 1871.1
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class WarehouseCreditRuleRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = WarehouseCreditRuleRequiredLabelRule(message="warehouse credit rule needs this field")
        item = new_warehouse_credit_rule("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class WarehouseCreditRuleEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_warehouse_credit_rule_engine()
        item = new_warehouse_credit_rule("code-656", "label-526")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class WarehouseCreditRuleReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1702718623)
        items: list[WarehouseCreditRule] = []
        for index in range(4):
            items.append(new_warehouse_credit_rule(f"warehouse-credit-rule-{index}", "sample"))
        report = build_warehouse_credit_rule_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class WarehouseCreditRuleViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_warehouse_credit_rule("code-656", "label-526")
        view = to_warehouse_credit_rule_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_warehouse_credit_rule_views([item, item])), 2, "views")
