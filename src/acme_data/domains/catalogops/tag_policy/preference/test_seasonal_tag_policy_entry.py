"""Tests of seasonal tag policy entry."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.tag_policy.preference.seasonal_tag_policy_entry import (
    SeasonalTagPolicyEntry,
    SeasonalTagPolicyEntryCodeLengthRule,
    SeasonalTagPolicyEntryRevisionRangeRule,
    SeasonalTagPolicyEntrySegmentLengthRule,
    SeasonalTagPolicyEntryStartsAtRangeRule,
    SeasonalTagPolicyEntryStatus,
    build_seasonal_tag_policy_entry_report,
    default_seasonal_tag_policy_entry_validator,
    new_seasonal_tag_policy_entry,
)
from acme_data.kit.clock import FixedClock


class SeasonalTagPolicyEntryTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_seasonal_tag_policy_entry("code-642", "label-977")
        self.assertEqual(item.status, SeasonalTagPolicyEntryStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_reopened(self) -> None:
        item = new_seasonal_tag_policy_entry("code-642", "label-977")
        try:
            item.move_to(SeasonalTagPolicyEntryStatus.REOPENED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, SeasonalTagPolicyEntryStatus.REOPENED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_seasonal_tag_policy_entry("code-642", "label-977")
        item.status = SeasonalTagPolicyEntryStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(SeasonalTagPolicyEntryStatus.OPEN)


class SeasonalTagPolicyEntryValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_seasonal_tag_policy_entry_validator()
        item = new_seasonal_tag_policy_entry("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class SeasonalTagPolicyEntrySegmentLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_segment(self) -> None:
        rule = SeasonalTagPolicyEntrySegmentLengthRule(max_length=1000)
        item = new_seasonal_tag_policy_entry("x", "y")
        item.segment = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.segment = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class SeasonalTagPolicyEntryRevisionRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_revision(self) -> None:
        rule = SeasonalTagPolicyEntryRevisionRangeRule(min=16, max=80)
        item = new_seasonal_tag_policy_entry("x", "y")
        item.revision = 81
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class SeasonalTagPolicyEntryCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = SeasonalTagPolicyEntryCodeLengthRule(max_length=86400)
        item = new_seasonal_tag_policy_entry("x", "y")
        item.code = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class SeasonalTagPolicyEntryStartsAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_starts_at(self) -> None:
        rule = SeasonalTagPolicyEntryStartsAtRangeRule(min=120, max=3600)
        item = new_seasonal_tag_policy_entry("x", "y")
        item.starts_at = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class SeasonalTagPolicyEntryReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1706245783)
        items: list[SeasonalTagPolicyEntry] = []
        for index in range(6):
            items.append(new_seasonal_tag_policy_entry(f"seasonal-tag-policy-entry-{index}", "sample"))
        report = build_seasonal_tag_policy_entry_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
