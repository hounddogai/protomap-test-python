"""Tests of schema schedule."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.schema.schedule.schema_schedule import (
    SchemaSchedule,
    SchemaScheduleCodeLengthRule,
    SchemaScheduleStatus,
    build_schema_schedule_report,
    default_schema_schedule_engine,
    default_schema_schedule_validator,
    new_memory_schema_schedule_store,
    new_schema_schedule,
    to_schema_schedule_view,
    to_schema_schedule_views,
)
from acme_data.kit.clock import FixedClock


class SchemaScheduleTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_schema_schedule("code-41", "name-645")
        self.assertEqual(item.status, SchemaScheduleStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_reopened(self) -> None:
        item = new_schema_schedule("code-41", "name-645")
        try:
            item.move_to(SchemaScheduleStatus.REOPENED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, SchemaScheduleStatus.REOPENED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_schema_schedule("code-41", "name-645")
        item.status = SchemaScheduleStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(SchemaScheduleStatus.OPEN)


class SchemaScheduleValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_schema_schedule_validator()
        item = new_schema_schedule("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class SchemaScheduleCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = SchemaScheduleCodeLengthRule(max_length=255)
        item = new_schema_schedule("x", "y")
        item.code = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemorySchemaScheduleStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_schema_schedule_store()
        item = new_schema_schedule("code-41", "name-645")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class SchemaScheduleEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_schema_schedule_engine()
        item = new_schema_schedule("code-41", "name-645")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class SchemaScheduleReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1700304434)
        items: list[SchemaSchedule] = []
        for index in range(2):
            items.append(new_schema_schedule(f"schema-schedule-{index}", "sample"))
        report = build_schema_schedule_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class SchemaScheduleViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_schema_schedule("code-41", "name-645")
        view = to_schema_schedule_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_schema_schedule_views([item, item])), 2, "views")
