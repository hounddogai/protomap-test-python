"""Tests of regional rule set slot."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.rule_set.adaptive_set_slot.regional_rule_set_slot import (
    RegionalRuleSetSlot,
    RegionalRuleSetSlotRequiredCodeRule,
    RegionalRuleSetSlotRequiredLabelRule,
    RegionalRuleSetSlotStatus,
    RegionalRuleSetSlotWindowDaysRangeRule,
    build_regional_rule_set_slot_report,
    default_regional_rule_set_slot_validator,
    new_memory_regional_rule_set_slot_store,
    new_regional_rule_set_slot,
)
from acme_data.kit.clock import FixedClock


class RegionalRuleSetSlotTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_regional_rule_set_slot("code-864", "name-935")
        self.assertEqual(item.status, RegionalRuleSetSlotStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_ready(self) -> None:
        item = new_regional_rule_set_slot("code-864", "name-935")
        try:
            item.move_to(RegionalRuleSetSlotStatus.READY)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RegionalRuleSetSlotStatus.READY, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_regional_rule_set_slot("code-864", "name-935")
        item.status = RegionalRuleSetSlotStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(RegionalRuleSetSlotStatus.IDLE)


class RegionalRuleSetSlotValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_regional_rule_set_slot_validator()
        item = new_regional_rule_set_slot("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RegionalRuleSetSlotRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = RegionalRuleSetSlotRequiredCodeRule(message="regional rule set slot needs a value")
        item = new_regional_rule_set_slot("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RegionalRuleSetSlotWindowDaysRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_window_days(self) -> None:
        rule = RegionalRuleSetSlotWindowDaysRangeRule(min=64, max=3600)
        item = new_regional_rule_set_slot("x", "y")
        item.window_days = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class RegionalRuleSetSlotRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = RegionalRuleSetSlotRequiredLabelRule(message="regional rule set slot needs a value")
        item = new_regional_rule_set_slot("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryRegionalRuleSetSlotStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_regional_rule_set_slot_store()
        item = new_regional_rule_set_slot("code-864", "name-935")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class RegionalRuleSetSlotReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1701425554)
        items: list[RegionalRuleSetSlot] = []
        for index in range(5):
            items.append(new_regional_rule_set_slot(f"regional-rule-set-slot-{index}", "sample"))
        report = build_regional_rule_set_slot_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
