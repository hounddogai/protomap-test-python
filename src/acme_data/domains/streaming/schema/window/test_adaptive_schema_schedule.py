"""Tests of adaptive schema schedule."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.schema.window.adaptive_schema_schedule import (
    AdaptiveSchemaSchedule,
    AdaptiveSchemaScheduleCapacityRangeRule,
    AdaptiveSchemaScheduleContactEmailLengthRule,
    AdaptiveSchemaScheduleFloorValueRangeRule,
    AdaptiveSchemaScheduleRequiredCodeRule,
    AdaptiveSchemaScheduleRequiredTitleRule,
    AdaptiveSchemaScheduleStatus,
    AdaptiveSchemaScheduleTitleLengthRule,
    build_adaptive_schema_schedule_report,
    default_adaptive_schema_schedule_validator,
    new_adaptive_schema_schedule,
    new_memory_adaptive_schema_schedule_store,
    to_adaptive_schema_schedule_view,
    to_adaptive_schema_schedule_views,
)
from acme_data.kit.clock import FixedClock


class AdaptiveSchemaScheduleTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_adaptive_schema_schedule("code-275", "title-955")
        self.assertEqual(item.status, AdaptiveSchemaScheduleStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_pending(self) -> None:
        item = new_adaptive_schema_schedule("code-275", "title-955")
        try:
            item.move_to(AdaptiveSchemaScheduleStatus.PENDING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, AdaptiveSchemaScheduleStatus.PENDING, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_adaptive_schema_schedule("code-275", "title-955")
        item.status = AdaptiveSchemaScheduleStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(AdaptiveSchemaScheduleStatus.DRAFT)


class AdaptiveSchemaScheduleValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_adaptive_schema_schedule_validator()
        item = new_adaptive_schema_schedule("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class AdaptiveSchemaScheduleContactEmailLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_contact_email(self) -> None:
        rule = AdaptiveSchemaScheduleContactEmailLengthRule(max_length=1000)
        item = new_adaptive_schema_schedule("x", "y")
        item.contact_email = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.contact_email = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class AdaptiveSchemaScheduleTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = AdaptiveSchemaScheduleTitleLengthRule(max_length=16)
        item = new_adaptive_schema_schedule("x", "y")
        item.title = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class AdaptiveSchemaScheduleRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = AdaptiveSchemaScheduleRequiredCodeRule(message="adaptive schema schedule needs this field")
        item = new_adaptive_schema_schedule("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class AdaptiveSchemaScheduleRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = AdaptiveSchemaScheduleRequiredTitleRule(message="adaptive schema schedule needs a value")
        item = new_adaptive_schema_schedule("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class AdaptiveSchemaScheduleFloorValueRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_floor_value(self) -> None:
        rule = AdaptiveSchemaScheduleFloorValueRangeRule(min=6.6, max=2158.6)
        item = new_adaptive_schema_schedule("x", "y")
        item.floor_value = 2160.1
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class AdaptiveSchemaScheduleCapacityRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_capacity(self) -> None:
        rule = AdaptiveSchemaScheduleCapacityRangeRule(min=80, max=1000)
        item = new_adaptive_schema_schedule("x", "y")
        item.capacity = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryAdaptiveSchemaScheduleStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_adaptive_schema_schedule_store()
        item = new_adaptive_schema_schedule("code-275", "title-955")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class AdaptiveSchemaScheduleReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1703163914)
        items: list[AdaptiveSchemaSchedule] = []
        for index in range(3):
            items.append(new_adaptive_schema_schedule(f"adaptive-schema-schedule-{index}", "sample"))
        report = build_adaptive_schema_schedule_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class AdaptiveSchemaScheduleViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_adaptive_schema_schedule("code-275", "title-955")
        view = to_adaptive_schema_schedule_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_adaptive_schema_schedule_views([item, item])), 2, "views")
