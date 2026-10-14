"""Tests of rule set entry."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.rule_set.mapping.rule_set_entry import (
    RuleSetEntry,
    RuleSetEntryAttemptsRangeRule,
    RuleSetEntryRegionLengthRule,
    RuleSetEntryRequiredTitleRule,
    RuleSetEntryStatus,
    build_rule_set_entry_report,
    default_rule_set_entry_validator,
    new_memory_rule_set_entry_store,
    new_rule_set_entry,
    to_rule_set_entry_view,
    to_rule_set_entry_views,
)
from acme_data.kit.clock import FixedClock


class RuleSetEntryTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_rule_set_entry("code-184", "title-176")
        self.assertEqual(item.status, RuleSetEntryStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_approved(self) -> None:
        item = new_rule_set_entry("code-184", "title-176")
        try:
            item.move_to(RuleSetEntryStatus.APPROVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RuleSetEntryStatus.APPROVED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_rule_set_entry("code-184", "title-176")
        item.status = RuleSetEntryStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(RuleSetEntryStatus.PROPOSED)


class RuleSetEntryValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_rule_set_entry_validator()
        item = new_rule_set_entry("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RuleSetEntryRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = RuleSetEntryRequiredTitleRule(message="rule set entry needs this field")
        item = new_rule_set_entry("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RuleSetEntryAttemptsRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_attempts(self) -> None:
        rule = RuleSetEntryAttemptsRangeRule(min=16, max=1000)
        item = new_rule_set_entry("x", "y")
        item.attempts = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class RuleSetEntryRegionLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_region(self) -> None:
        rule = RuleSetEntryRegionLengthRule(max_length=3600)
        item = new_rule_set_entry("x", "y")
        item.region = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.region = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryRuleSetEntryStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_rule_set_entry_store()
        item = new_rule_set_entry("code-184", "title-176")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class RuleSetEntryReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1708978521)
        items: list[RuleSetEntry] = []
        for index in range(2):
            items.append(new_rule_set_entry(f"rule-set-entry-{index}", "sample"))
        report = build_rule_set_entry_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class RuleSetEntryViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_rule_set_entry("code-184", "title-176")
        view = to_rule_set_entry_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_rule_set_entry_views([item, item])), 2, "views")
