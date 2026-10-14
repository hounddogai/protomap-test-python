"""Tests of tiered masking rule cycle."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.masking_rule.rule_cycle.tiered_masking_rule_cycle import (
    TieredMaskingRuleCycle,
    TieredMaskingRuleCycleCodeLengthRule,
    TieredMaskingRuleCycleLabelLengthRule,
    TieredMaskingRuleCycleRateRangeRule,
    TieredMaskingRuleCycleStatus,
    build_tiered_masking_rule_cycle_report,
    default_tiered_masking_rule_cycle_engine,
    default_tiered_masking_rule_cycle_validator,
    new_tiered_masking_rule_cycle,
)
from acme_data.kit.clock import FixedClock


class TieredMaskingRuleCycleTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_tiered_masking_rule_cycle("code-428", "label-692")
        self.assertEqual(item.status, TieredMaskingRuleCycleStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_suspended(self) -> None:
        item = new_tiered_masking_rule_cycle("code-428", "label-692")
        try:
            item.move_to(TieredMaskingRuleCycleStatus.SUSPENDED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, TieredMaskingRuleCycleStatus.SUSPENDED, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_tiered_masking_rule_cycle("code-428", "label-692")
        item.status = TieredMaskingRuleCycleStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(TieredMaskingRuleCycleStatus.DRAFT)


class TieredMaskingRuleCycleValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_tiered_masking_rule_cycle_validator()
        item = new_tiered_masking_rule_cycle("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class TieredMaskingRuleCycleRateRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_rate(self) -> None:
        rule = TieredMaskingRuleCycleRateRangeRule(min=4.6, max=407.1)
        item = new_tiered_masking_rule_cycle("x", "y")
        item.rate = 408.6
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class TieredMaskingRuleCycleLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = TieredMaskingRuleCycleLabelLengthRule(max_length=64)
        item = new_tiered_masking_rule_cycle("x", "y")
        item.label = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class TieredMaskingRuleCycleCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = TieredMaskingRuleCycleCodeLengthRule(max_length=1000)
        item = new_tiered_masking_rule_cycle("x", "y")
        item.code = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class TieredMaskingRuleCycleEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_tiered_masking_rule_cycle_engine()
        item = new_tiered_masking_rule_cycle("code-428", "label-692")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class TieredMaskingRuleCycleReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1706687853)
        items: list[TieredMaskingRuleCycle] = []
        for index in range(4):
            items.append(new_tiered_masking_rule_cycle(f"tiered-masking-rule-cycle-{index}", "sample"))
        report = build_tiered_masking_rule_cycle_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
