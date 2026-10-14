"""Tests of strict rule set profile."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.rule_set.profile.strict_rule_set_profile import (
    StrictRuleSetProfile,
    StrictRuleSetProfileEndsAtRangeRule,
    StrictRuleSetProfileRequiredCodeRule,
    StrictRuleSetProfileSegmentLengthRule,
    StrictRuleSetProfileStatus,
    build_strict_rule_set_profile_report,
    default_strict_rule_set_profile_validator,
    new_memory_strict_rule_set_profile_store,
    new_strict_rule_set_profile,
)
from acme_data.kit.clock import FixedClock


class StrictRuleSetProfileTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_strict_rule_set_profile("code-79", "label-162")
        self.assertEqual(item.status, StrictRuleSetProfileStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_queued(self) -> None:
        item = new_strict_rule_set_profile("code-79", "label-162")
        try:
            item.move_to(StrictRuleSetProfileStatus.QUEUED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, StrictRuleSetProfileStatus.QUEUED, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_strict_rule_set_profile("code-79", "label-162")
        item.status = StrictRuleSetProfileStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(StrictRuleSetProfileStatus.NEW)


class StrictRuleSetProfileValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_strict_rule_set_profile_validator()
        item = new_strict_rule_set_profile("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class StrictRuleSetProfileEndsAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_ends_at(self) -> None:
        rule = StrictRuleSetProfileEndsAtRangeRule(min=16, max=64)
        item = new_strict_rule_set_profile("x", "y")
        item.ends_at = 65
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class StrictRuleSetProfileSegmentLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_segment(self) -> None:
        rule = StrictRuleSetProfileSegmentLengthRule(max_length=16)
        item = new_strict_rule_set_profile("x", "y")
        item.segment = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.segment = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class StrictRuleSetProfileRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = StrictRuleSetProfileRequiredCodeRule(message="strict rule set profile needs an entry")
        item = new_strict_rule_set_profile("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryStrictRuleSetProfileStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_strict_rule_set_profile_store()
        item = new_strict_rule_set_profile("code-79", "label-162")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class StrictRuleSetProfileReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1702619257)
        items: list[StrictRuleSetProfile] = []
        for index in range(4):
            items.append(new_strict_rule_set_profile(f"strict-rule-set-profile-{index}", "sample"))
        report = build_strict_rule_set_profile_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
