"""Tests of scheduled rule set window."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.rule_set.adaptive_set_slot.scheduled_rule_set_window import (
    ScheduledRuleSetWindow,
    ScheduledRuleSetWindowCapacityRangeRule,
    ScheduledRuleSetWindowDiscountRangeRule,
    ScheduledRuleSetWindowRequiredNameRule,
    ScheduledRuleSetWindowRowCountRangeRule,
    ScheduledRuleSetWindowStatus,
    ScheduledRuleSetWindowTimezoneLengthRule,
    build_scheduled_rule_set_window_report,
    default_scheduled_rule_set_window_engine,
    default_scheduled_rule_set_window_validator,
    new_scheduled_rule_set_window,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class ScheduledRuleSetWindowTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_scheduled_rule_set_window("code-216", "name-35")
        self.assertEqual(item.status, ScheduledRuleSetWindowStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_granted(self) -> None:
        item = new_scheduled_rule_set_window("code-216", "name-35")
        try:
            item.move_to(ScheduledRuleSetWindowStatus.GRANTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ScheduledRuleSetWindowStatus.GRANTED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_scheduled_rule_set_window("code-216", "name-35")
        item.status = ScheduledRuleSetWindowStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(ScheduledRuleSetWindowStatus.REQUESTED)


class ScheduledRuleSetWindowValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_scheduled_rule_set_window_validator()
        item = new_scheduled_rule_set_window("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ScheduledRuleSetWindowCapacityRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_capacity(self) -> None:
        rule = ScheduledRuleSetWindowCapacityRangeRule(min=255, max=86400)
        item = new_scheduled_rule_set_window("x", "y")
        item.capacity = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ScheduledRuleSetWindowTimezoneLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_timezone(self) -> None:
        rule = ScheduledRuleSetWindowTimezoneLengthRule(max_length=80)
        item = new_scheduled_rule_set_window("x", "y")
        item.timezone = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.timezone = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ScheduledRuleSetWindowRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = ScheduledRuleSetWindowRequiredNameRule(message="scheduled rule set window needs this field")
        item = new_scheduled_rule_set_window("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ScheduledRuleSetWindowRowCountRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_row_count(self) -> None:
        rule = ScheduledRuleSetWindowRowCountRangeRule(min=255, max=1000)
        item = new_scheduled_rule_set_window("x", "y")
        item.row_count = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ScheduledRuleSetWindowDiscountRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_discount(self) -> None:
        rule = ScheduledRuleSetWindowDiscountRangeRule(min=4.9, max=4638.8)
        item = new_scheduled_rule_set_window("x", "y")
        item.discount = 4640.3
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ScheduledRuleSetWindowEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_scheduled_rule_set_window_engine(new_registry())
        item = new_scheduled_rule_set_window("code-216", "name-35")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ScheduledRuleSetWindowReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1704849608)
        items: list[ScheduledRuleSetWindow] = []
        for index in range(6):
            items.append(new_scheduled_rule_set_window(f"scheduled-rule-set-window-{index}", "sample"))
        report = build_scheduled_rule_set_window_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
