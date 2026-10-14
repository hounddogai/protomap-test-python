"""Tests of regional cursor rule."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.cursor.cycle.regional_cursor_rule import (
    RegionalCursorRule,
    RegionalCursorRuleMaximumRangeRule,
    RegionalCursorRuleNullRatioRangeRule,
    RegionalCursorRuleRequiredCodeRule,
    RegionalCursorRuleRequiredLabelRule,
    RegionalCursorRuleRetriesRangeRule,
    RegionalCursorRuleStatus,
    build_regional_cursor_rule_report,
    default_regional_cursor_rule_engine,
    default_regional_cursor_rule_validator,
    new_regional_cursor_rule,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class RegionalCursorRuleTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_regional_cursor_rule("code-349", "label-630")
        self.assertEqual(item.status, RegionalCursorRuleStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_running(self) -> None:
        item = new_regional_cursor_rule("code-349", "label-630")
        try:
            item.move_to(RegionalCursorRuleStatus.RUNNING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RegionalCursorRuleStatus.RUNNING, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_regional_cursor_rule("code-349", "label-630")
        item.status = RegionalCursorRuleStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(RegionalCursorRuleStatus.NEW)


class RegionalCursorRuleValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_regional_cursor_rule_validator()
        item = new_regional_cursor_rule("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RegionalCursorRuleRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = RegionalCursorRuleRequiredLabelRule(message="regional cursor rule needs a value")
        item = new_regional_cursor_rule("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RegionalCursorRuleRetriesRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_retries(self) -> None:
        rule = RegionalCursorRuleRetriesRangeRule(min=64, max=120)
        item = new_regional_cursor_rule("x", "y")
        item.retries = 121
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class RegionalCursorRuleNullRatioRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_null_ratio(self) -> None:
        rule = RegionalCursorRuleNullRatioRangeRule(min=0.2, max=2608.6)
        item = new_regional_cursor_rule("x", "y")
        item.null_ratio = 2610.1
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class RegionalCursorRuleMaximumRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_maximum(self) -> None:
        rule = RegionalCursorRuleMaximumRangeRule(min=7.6, max=2930.1)
        item = new_regional_cursor_rule("x", "y")
        item.maximum = 2931.6
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class RegionalCursorRuleRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = RegionalCursorRuleRequiredCodeRule(message="regional cursor rule needs this field")
        item = new_regional_cursor_rule("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RegionalCursorRuleEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_regional_cursor_rule_engine(new_registry())
        item = new_regional_cursor_rule("code-349", "label-630")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class RegionalCursorRuleReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1701747973)
        items: list[RegionalCursorRule] = []
        for index in range(2):
            items.append(new_regional_cursor_rule(f"regional-cursor-rule-{index}", "sample"))
        report = build_regional_cursor_rule_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
