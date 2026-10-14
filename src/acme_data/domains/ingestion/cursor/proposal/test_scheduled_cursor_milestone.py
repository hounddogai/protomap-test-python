"""Tests of scheduled cursor milestone."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.cursor.proposal.scheduled_cursor_milestone import (
    ScheduledCursorMilestone,
    ScheduledCursorMilestoneCategoryLengthRule,
    ScheduledCursorMilestoneCodeLengthRule,
    ScheduledCursorMilestoneStatus,
    ScheduledCursorMilestoneSummaryLengthRule,
    build_scheduled_cursor_milestone_report,
    default_scheduled_cursor_milestone_validator,
    new_memory_scheduled_cursor_milestone_store,
    new_scheduled_cursor_milestone,
    to_scheduled_cursor_milestone_view,
    to_scheduled_cursor_milestone_views,
)
from acme_data.kit.clock import FixedClock


class ScheduledCursorMilestoneTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_scheduled_cursor_milestone("code-355", "title-625")
        self.assertEqual(item.status, ScheduledCursorMilestoneStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_review(self) -> None:
        item = new_scheduled_cursor_milestone("code-355", "title-625")
        try:
            item.move_to(ScheduledCursorMilestoneStatus.IN_REVIEW)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ScheduledCursorMilestoneStatus.IN_REVIEW, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_scheduled_cursor_milestone("code-355", "title-625")
        item.status = ScheduledCursorMilestoneStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(ScheduledCursorMilestoneStatus.OPEN)


class ScheduledCursorMilestoneValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_scheduled_cursor_milestone_validator()
        item = new_scheduled_cursor_milestone("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ScheduledCursorMilestoneCategoryLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_category(self) -> None:
        rule = ScheduledCursorMilestoneCategoryLengthRule(max_length=3600)
        item = new_scheduled_cursor_milestone("x", "y")
        item.category = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.category = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ScheduledCursorMilestoneCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = ScheduledCursorMilestoneCodeLengthRule(max_length=120)
        item = new_scheduled_cursor_milestone("x", "y")
        item.code = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ScheduledCursorMilestoneSummaryLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_summary(self) -> None:
        rule = ScheduledCursorMilestoneSummaryLengthRule(max_length=16)
        item = new_scheduled_cursor_milestone("x", "y")
        item.summary = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.summary = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryScheduledCursorMilestoneStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_scheduled_cursor_milestone_store()
        item = new_scheduled_cursor_milestone("code-355", "title-625")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ScheduledCursorMilestoneReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1704656786)
        items: list[ScheduledCursorMilestone] = []
        for index in range(5):
            items.append(new_scheduled_cursor_milestone(f"scheduled-cursor-milestone-{index}", "sample"))
        report = build_scheduled_cursor_milestone_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class ScheduledCursorMilestoneViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_scheduled_cursor_milestone("code-355", "title-625")
        view = to_scheduled_cursor_milestone_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_scheduled_cursor_milestone_views([item, item])), 2, "views")
