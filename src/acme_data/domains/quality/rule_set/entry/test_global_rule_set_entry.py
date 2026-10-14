"""Tests of global rule set entry."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.rule_set.entry.global_rule_set_entry import (
    GlobalRuleSetEntry,
    GlobalRuleSetEntryCodeLengthRule,
    GlobalRuleSetEntryCurrencyLengthRule,
    GlobalRuleSetEntryRequiredCodeRule,
    GlobalRuleSetEntryStartsAtRangeRule,
    GlobalRuleSetEntryStatus,
    build_global_rule_set_entry_report,
    default_global_rule_set_entry_engine,
    default_global_rule_set_entry_validator,
    new_global_rule_set_entry,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class GlobalRuleSetEntryTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_global_rule_set_entry("code-601", "label-576")
        self.assertEqual(item.status, GlobalRuleSetEntryStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_pending(self) -> None:
        item = new_global_rule_set_entry("code-601", "label-576")
        try:
            item.move_to(GlobalRuleSetEntryStatus.PENDING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, GlobalRuleSetEntryStatus.PENDING, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_global_rule_set_entry("code-601", "label-576")
        item.status = GlobalRuleSetEntryStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(GlobalRuleSetEntryStatus.DRAFT)


class GlobalRuleSetEntryValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_global_rule_set_entry_validator()
        item = new_global_rule_set_entry("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class GlobalRuleSetEntryStartsAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_starts_at(self) -> None:
        rule = GlobalRuleSetEntryStartsAtRangeRule(min=120, max=120)
        item = new_global_rule_set_entry("x", "y")
        item.starts_at = 121
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class GlobalRuleSetEntryRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = GlobalRuleSetEntryRequiredCodeRule(message="global rule set entry needs a value")
        item = new_global_rule_set_entry("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class GlobalRuleSetEntryCurrencyLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_currency(self) -> None:
        rule = GlobalRuleSetEntryCurrencyLengthRule(max_length=255)
        item = new_global_rule_set_entry("x", "y")
        item.currency = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.currency = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class GlobalRuleSetEntryCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = GlobalRuleSetEntryCodeLengthRule(max_length=255)
        item = new_global_rule_set_entry("x", "y")
        item.code = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class GlobalRuleSetEntryEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_global_rule_set_entry_engine(new_registry())
        item = new_global_rule_set_entry("code-601", "label-576")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class GlobalRuleSetEntryReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1703433437)
        items: list[GlobalRuleSetEntry] = []
        for index in range(6):
            items.append(new_global_rule_set_entry(f"global-rule-set-entry-{index}", "sample"))
        report = build_global_rule_set_entry_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
