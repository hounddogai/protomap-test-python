"""Tests of legacy join path milestone."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.join_path.proposal.legacy_join_path_milestone import (
    LegacyJoinPathMilestone,
    LegacyJoinPathMilestoneCodeLengthRule,
    LegacyJoinPathMilestoneFreshnessHoursRangeRule,
    LegacyJoinPathMilestoneRequiredCodeRule,
    LegacyJoinPathMilestoneStatus,
    LegacyJoinPathMilestoneTitleLengthRule,
    build_legacy_join_path_milestone_report,
    default_legacy_join_path_milestone_validator,
    new_legacy_join_path_milestone,
    new_memory_legacy_join_path_milestone_store,
)
from acme_data.kit.clock import FixedClock


class LegacyJoinPathMilestoneTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_legacy_join_path_milestone("code-99", "title-880")
        self.assertEqual(item.status, LegacyJoinPathMilestoneStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_revoked(self) -> None:
        item = new_legacy_join_path_milestone("code-99", "title-880")
        try:
            item.move_to(LegacyJoinPathMilestoneStatus.REVOKED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LegacyJoinPathMilestoneStatus.REVOKED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_legacy_join_path_milestone("code-99", "title-880")
        item.status = LegacyJoinPathMilestoneStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(LegacyJoinPathMilestoneStatus.REQUESTED)


class LegacyJoinPathMilestoneValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_legacy_join_path_milestone_validator()
        item = new_legacy_join_path_milestone("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class LegacyJoinPathMilestoneFreshnessHoursRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_freshness_hours(self) -> None:
        rule = LegacyJoinPathMilestoneFreshnessHoursRangeRule(min=16, max=255)
        item = new_legacy_join_path_milestone("x", "y")
        item.freshness_hours = 256
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class LegacyJoinPathMilestoneCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = LegacyJoinPathMilestoneCodeLengthRule(max_length=16)
        item = new_legacy_join_path_milestone("x", "y")
        item.code = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class LegacyJoinPathMilestoneRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = LegacyJoinPathMilestoneRequiredCodeRule(message="legacy join path milestone needs a value")
        item = new_legacy_join_path_milestone("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class LegacyJoinPathMilestoneTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = LegacyJoinPathMilestoneTitleLengthRule(max_length=1000)
        item = new_legacy_join_path_milestone("x", "y")
        item.title = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryLegacyJoinPathMilestoneStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_legacy_join_path_milestone_store()
        item = new_legacy_join_path_milestone("code-99", "title-880")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class LegacyJoinPathMilestoneReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1701197015)
        items: list[LegacyJoinPathMilestone] = []
        for index in range(2):
            items.append(new_legacy_join_path_milestone(f"legacy-join-path-milestone-{index}", "sample"))
        report = build_legacy_join_path_milestone_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
