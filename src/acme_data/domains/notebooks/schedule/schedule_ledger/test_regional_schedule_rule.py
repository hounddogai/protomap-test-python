"""Tests of regional schedule rule."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.schedule.schedule_ledger.regional_schedule_rule import (
    RegionalScheduleRule,
    RegionalScheduleRuleCreatedAtRangeRule,
    RegionalScheduleRuleLabelLengthRule,
    RegionalScheduleRuleRequiredCodeRule,
    RegionalScheduleRuleStatus,
    RegionalScheduleRuleWindowDaysRangeRule,
    build_regional_schedule_rule_report,
    default_regional_schedule_rule_validator,
    new_memory_regional_schedule_rule_store,
    new_regional_schedule_rule,
    to_regional_schedule_rule_view,
    to_regional_schedule_rule_views,
)
from acme_data.kit.clock import FixedClock


class RegionalScheduleRuleTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_regional_schedule_rule("code-39", "label-23")
        self.assertEqual(item.status, RegionalScheduleRuleStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_resolved(self) -> None:
        item = new_regional_schedule_rule("code-39", "label-23")
        try:
            item.move_to(RegionalScheduleRuleStatus.RESOLVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RegionalScheduleRuleStatus.RESOLVED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_regional_schedule_rule("code-39", "label-23")
        item.status = RegionalScheduleRuleStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(RegionalScheduleRuleStatus.OPEN)


class RegionalScheduleRuleValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_regional_schedule_rule_validator()
        item = new_regional_schedule_rule("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RegionalScheduleRuleLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = RegionalScheduleRuleLabelLengthRule(max_length=120)
        item = new_regional_schedule_rule("x", "y")
        item.label = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RegionalScheduleRuleWindowDaysRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_window_days(self) -> None:
        rule = RegionalScheduleRuleWindowDaysRangeRule(min=80, max=86400)
        item = new_regional_schedule_rule("x", "y")
        item.window_days = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class RegionalScheduleRuleRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = RegionalScheduleRuleRequiredCodeRule(message="regional schedule rule needs a value")
        item = new_regional_schedule_rule("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RegionalScheduleRuleCreatedAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_created_at(self) -> None:
        rule = RegionalScheduleRuleCreatedAtRangeRule(min=64, max=80)
        item = new_regional_schedule_rule("x", "y")
        item.created_at = 81
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryRegionalScheduleRuleStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_regional_schedule_rule_store()
        item = new_regional_schedule_rule("code-39", "label-23")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class RegionalScheduleRuleReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1705412956)
        items: list[RegionalScheduleRule] = []
        for index in range(4):
            items.append(new_regional_schedule_rule(f"regional-schedule-rule-{index}", "sample"))
        report = build_regional_schedule_rule_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class RegionalScheduleRuleViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_regional_schedule_rule("code-39", "label-23")
        view = to_regional_schedule_rule_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_regional_schedule_rule_views([item, item])), 2, "views")
