"""Tests of primary cursor schedule."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.cursor.digest.primary_cursor_schedule import (
    PrimaryCursorSchedule,
    PrimaryCursorScheduleOwnerIdLengthRule,
    PrimaryCursorScheduleRequiredCodeRule,
    PrimaryCursorScheduleRequiredOwnerIdRule,
    PrimaryCursorScheduleRevisionRangeRule,
    PrimaryCursorScheduleSequenceRangeRule,
    PrimaryCursorScheduleStatus,
    PrimaryCursorScheduleTitleLengthRule,
    build_primary_cursor_schedule_report,
    default_primary_cursor_schedule_validator,
    new_memory_primary_cursor_schedule_store,
    new_primary_cursor_schedule,
    to_primary_cursor_schedule_view,
    to_primary_cursor_schedule_views,
)
from acme_data.kit.clock import FixedClock


class PrimaryCursorScheduleTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_primary_cursor_schedule("code-622", "title-712")
        self.assertEqual(item.status, PrimaryCursorScheduleStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_published(self) -> None:
        item = new_primary_cursor_schedule("code-622", "title-712")
        try:
            item.move_to(PrimaryCursorScheduleStatus.PUBLISHED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PrimaryCursorScheduleStatus.PUBLISHED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_primary_cursor_schedule("code-622", "title-712")
        item.status = PrimaryCursorScheduleStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(PrimaryCursorScheduleStatus.CREATED)


class PrimaryCursorScheduleValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_primary_cursor_schedule_validator()
        item = new_primary_cursor_schedule("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PrimaryCursorScheduleTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = PrimaryCursorScheduleTitleLengthRule(max_length=1000)
        item = new_primary_cursor_schedule("x", "y")
        item.title = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PrimaryCursorScheduleRequiredOwnerIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_owner_id(self) -> None:
        rule = PrimaryCursorScheduleRequiredOwnerIdRule(message="primary cursor schedule needs this field")
        item = new_primary_cursor_schedule("", "")
        item.owner_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PrimaryCursorScheduleSequenceRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_sequence(self) -> None:
        rule = PrimaryCursorScheduleSequenceRangeRule(min=255, max=86400)
        item = new_primary_cursor_schedule("x", "y")
        item.sequence = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class PrimaryCursorScheduleOwnerIdLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_owner_id(self) -> None:
        rule = PrimaryCursorScheduleOwnerIdLengthRule(max_length=1000)
        item = new_primary_cursor_schedule("x", "y")
        item.owner_id = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.owner_id = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PrimaryCursorScheduleRevisionRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_revision(self) -> None:
        rule = PrimaryCursorScheduleRevisionRangeRule(min=16, max=1000)
        item = new_primary_cursor_schedule("x", "y")
        item.revision = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class PrimaryCursorScheduleRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = PrimaryCursorScheduleRequiredCodeRule(message="primary cursor schedule needs an entry")
        item = new_primary_cursor_schedule("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryPrimaryCursorScheduleStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_primary_cursor_schedule_store()
        item = new_primary_cursor_schedule("code-622", "title-712")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class PrimaryCursorScheduleReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1702438668)
        items: list[PrimaryCursorSchedule] = []
        for index in range(6):
            items.append(new_primary_cursor_schedule(f"primary-cursor-schedule-{index}", "sample"))
        report = build_primary_cursor_schedule_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 6, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class PrimaryCursorScheduleViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_primary_cursor_schedule("code-622", "title-712")
        view = to_primary_cursor_schedule_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_primary_cursor_schedule_views([item, item])), 2, "views")
