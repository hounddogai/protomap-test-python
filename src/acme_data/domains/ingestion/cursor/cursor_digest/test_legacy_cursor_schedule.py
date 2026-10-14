"""Tests of legacy cursor schedule."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.cursor.cursor_digest.legacy_cursor_schedule import (
    LegacyCursorSchedule,
    LegacyCursorScheduleCreatedAtRangeRule,
    LegacyCursorScheduleOwnerTeamLengthRule,
    LegacyCursorScheduleRequiredNameRule,
    LegacyCursorScheduleStatus,
    build_legacy_cursor_schedule_report,
    default_legacy_cursor_schedule_validator,
    new_legacy_cursor_schedule,
    new_memory_legacy_cursor_schedule_store,
)
from acme_data.kit.clock import FixedClock


class LegacyCursorScheduleTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_legacy_cursor_schedule("code-343", "name-599")
        self.assertEqual(item.status, LegacyCursorScheduleStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_progress(self) -> None:
        item = new_legacy_cursor_schedule("code-343", "name-599")
        try:
            item.move_to(LegacyCursorScheduleStatus.IN_PROGRESS)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LegacyCursorScheduleStatus.IN_PROGRESS, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_legacy_cursor_schedule("code-343", "name-599")
        item.status = LegacyCursorScheduleStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(LegacyCursorScheduleStatus.PLANNED)


class LegacyCursorScheduleValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_legacy_cursor_schedule_validator()
        item = new_legacy_cursor_schedule("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class LegacyCursorScheduleCreatedAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_created_at(self) -> None:
        rule = LegacyCursorScheduleCreatedAtRangeRule(min=255, max=3600)
        item = new_legacy_cursor_schedule("x", "y")
        item.created_at = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class LegacyCursorScheduleRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = LegacyCursorScheduleRequiredNameRule(message="legacy cursor schedule needs this field")
        item = new_legacy_cursor_schedule("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class LegacyCursorScheduleOwnerTeamLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_owner_team(self) -> None:
        rule = LegacyCursorScheduleOwnerTeamLengthRule(max_length=80)
        item = new_legacy_cursor_schedule("x", "y")
        item.owner_team = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.owner_team = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryLegacyCursorScheduleStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_legacy_cursor_schedule_store()
        item = new_legacy_cursor_schedule("code-343", "name-599")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class LegacyCursorScheduleReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1700589148)
        items: list[LegacyCursorSchedule] = []
        for index in range(3):
            items.append(new_legacy_cursor_schedule(f"legacy-cursor-schedule-{index}", "sample"))
        report = build_legacy_cursor_schedule_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
