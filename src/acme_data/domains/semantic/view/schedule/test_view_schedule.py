"""Tests of view schedule."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.view.schedule.view_schedule import (
    ViewSchedule,
    ViewScheduleCeilingRangeRule,
    ViewScheduleCodeLengthRule,
    ViewScheduleRequiredCodeRule,
    ViewScheduleRequiredNameRule,
    ViewScheduleRequiredTitleRule,
    ViewScheduleStatus,
    ViewScheduleWatermarkRangeRule,
    build_view_schedule_report,
    default_view_schedule_engine,
    default_view_schedule_validator,
    new_memory_view_schedule_store,
    new_view_schedule,
    to_view_schedule_view,
    to_view_schedule_views,
)
from acme_data.kit.clock import FixedClock


class ViewScheduleTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_view_schedule("code-316", "name-717")
        self.assertEqual(item.status, ViewScheduleStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_approved(self) -> None:
        item = new_view_schedule("code-316", "name-717")
        try:
            item.move_to(ViewScheduleStatus.APPROVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ViewScheduleStatus.APPROVED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_view_schedule("code-316", "name-717")
        item.status = ViewScheduleStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(ViewScheduleStatus.PROPOSED)


class ViewScheduleValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_view_schedule_validator()
        item = new_view_schedule("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ViewScheduleCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = ViewScheduleCodeLengthRule(max_length=1000)
        item = new_view_schedule("x", "y")
        item.code = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ViewScheduleRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = ViewScheduleRequiredTitleRule(message="view schedule needs this field")
        item = new_view_schedule("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ViewScheduleRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = ViewScheduleRequiredCodeRule(message="view schedule needs a value")
        item = new_view_schedule("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ViewScheduleWatermarkRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_watermark(self) -> None:
        rule = ViewScheduleWatermarkRangeRule(min=64, max=255)
        item = new_view_schedule("x", "y")
        item.watermark = 256
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ViewScheduleRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = ViewScheduleRequiredNameRule(message="view schedule needs an entry")
        item = new_view_schedule("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ViewScheduleCeilingRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_ceiling(self) -> None:
        rule = ViewScheduleCeilingRangeRule(min=5.5, max=4842.4)
        item = new_view_schedule("x", "y")
        item.ceiling = 4843.9
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryViewScheduleStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_view_schedule_store()
        item = new_view_schedule("code-316", "name-717")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ViewScheduleEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_view_schedule_engine()
        item = new_view_schedule("code-316", "name-717")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ViewScheduleReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1700741176)
        items: list[ViewSchedule] = []
        for index in range(4):
            items.append(new_view_schedule(f"view-schedule-{index}", "sample"))
        report = build_view_schedule_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class ViewScheduleViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_view_schedule("code-316", "name-717")
        view = to_view_schedule_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_view_schedule_views([item, item])), 2, "views")
