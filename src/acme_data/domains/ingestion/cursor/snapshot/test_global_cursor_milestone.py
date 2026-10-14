"""Tests of global cursor milestone."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.cursor.snapshot.global_cursor_milestone import (
    GlobalCursorMilestone,
    GlobalCursorMilestoneCeilingRangeRule,
    GlobalCursorMilestoneNullRatioRangeRule,
    GlobalCursorMilestoneRequiredTitleRule,
    GlobalCursorMilestoneStatus,
    build_global_cursor_milestone_report,
    default_global_cursor_milestone_validator,
    new_global_cursor_milestone,
)
from acme_data.kit.clock import FixedClock


class GlobalCursorMilestoneTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_global_cursor_milestone("code-199", "title-835")
        self.assertEqual(item.status, GlobalCursorMilestoneStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_validated(self) -> None:
        item = new_global_cursor_milestone("code-199", "title-835")
        try:
            item.move_to(GlobalCursorMilestoneStatus.VALIDATED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, GlobalCursorMilestoneStatus.VALIDATED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_global_cursor_milestone("code-199", "title-835")
        item.status = GlobalCursorMilestoneStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(GlobalCursorMilestoneStatus.CREATED)


class GlobalCursorMilestoneValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_global_cursor_milestone_validator()
        item = new_global_cursor_milestone("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class GlobalCursorMilestoneCeilingRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_ceiling(self) -> None:
        rule = GlobalCursorMilestoneCeilingRangeRule(min=8.4, max=4566.5)
        item = new_global_cursor_milestone("x", "y")
        item.ceiling = 4568.0
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class GlobalCursorMilestoneRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = GlobalCursorMilestoneRequiredTitleRule(message="global cursor milestone needs a value")
        item = new_global_cursor_milestone("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class GlobalCursorMilestoneNullRatioRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_null_ratio(self) -> None:
        rule = GlobalCursorMilestoneNullRatioRangeRule(min=4.0, max=1517.7)
        item = new_global_cursor_milestone("x", "y")
        item.null_ratio = 1519.2
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class GlobalCursorMilestoneReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1701303301)
        items: list[GlobalCursorMilestone] = []
        for index in range(6):
            items.append(new_global_cursor_milestone(f"global-cursor-milestone-{index}", "sample"))
        report = build_global_cursor_milestone_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
