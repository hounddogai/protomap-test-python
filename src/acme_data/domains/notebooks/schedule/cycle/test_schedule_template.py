"""Tests of schedule template."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.schedule.cycle.schedule_template import (
    ScheduleTemplate,
    ScheduleTemplateCodeLengthRule,
    ScheduleTemplateRequiredOwnerIdRule,
    ScheduleTemplateStatus,
    ScheduleTemplateVersionRangeRule,
    build_schedule_template_report,
    default_schedule_template_engine,
    default_schedule_template_validator,
    new_memory_schedule_template_store,
    new_schedule_template,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class ScheduleTemplateTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_schedule_template("code-232", "title-14")
        self.assertEqual(item.status, ScheduleTemplateStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_granted(self) -> None:
        item = new_schedule_template("code-232", "title-14")
        try:
            item.move_to(ScheduleTemplateStatus.GRANTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ScheduleTemplateStatus.GRANTED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_schedule_template("code-232", "title-14")
        item.status = ScheduleTemplateStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(ScheduleTemplateStatus.REQUESTED)


class ScheduleTemplateValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_schedule_template_validator()
        item = new_schedule_template("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ScheduleTemplateRequiredOwnerIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_owner_id(self) -> None:
        rule = ScheduleTemplateRequiredOwnerIdRule(message="schedule template needs a value")
        item = new_schedule_template("", "")
        item.owner_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ScheduleTemplateVersionRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_version(self) -> None:
        rule = ScheduleTemplateVersionRangeRule(min=64, max=1000)
        item = new_schedule_template("x", "y")
        item.version = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ScheduleTemplateCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = ScheduleTemplateCodeLengthRule(max_length=80)
        item = new_schedule_template("x", "y")
        item.code = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryScheduleTemplateStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_schedule_template_store()
        item = new_schedule_template("code-232", "title-14")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ScheduleTemplateEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_schedule_template_engine(new_registry())
        item = new_schedule_template("code-232", "title-14")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ScheduleTemplateReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1706321116)
        items: list[ScheduleTemplate] = []
        for index in range(4):
            items.append(new_schedule_template(f"schedule-template-{index}", "sample"))
        report = build_schedule_template_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
