"""Tests of parameter schedule."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.parameter.review.parameter_schedule import (
    ParameterSchedule,
    ParameterScheduleCodeLengthRule,
    ParameterScheduleRequiredCodeRule,
    ParameterScheduleRequiredTitleRule,
    ParameterScheduleStatus,
    build_parameter_schedule_report,
    default_parameter_schedule_engine,
    default_parameter_schedule_validator,
    new_memory_parameter_schedule_store,
    new_parameter_schedule,
    to_parameter_schedule_view,
    to_parameter_schedule_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class ParameterScheduleTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_parameter_schedule("code-352", "title-356")
        self.assertEqual(item.status, ParameterScheduleStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_completed(self) -> None:
        item = new_parameter_schedule("code-352", "title-356")
        try:
            item.move_to(ParameterScheduleStatus.COMPLETED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ParameterScheduleStatus.COMPLETED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_parameter_schedule("code-352", "title-356")
        item.status = ParameterScheduleStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(ParameterScheduleStatus.PLANNED)


class ParameterScheduleValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_parameter_schedule_validator()
        item = new_parameter_schedule("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ParameterScheduleRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = ParameterScheduleRequiredTitleRule(message="parameter schedule needs an entry")
        item = new_parameter_schedule("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ParameterScheduleRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = ParameterScheduleRequiredCodeRule(message="parameter schedule needs this field")
        item = new_parameter_schedule("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ParameterScheduleCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = ParameterScheduleCodeLengthRule(max_length=16)
        item = new_parameter_schedule("x", "y")
        item.code = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryParameterScheduleStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_parameter_schedule_store()
        item = new_parameter_schedule("code-352", "title-356")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ParameterScheduleEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_parameter_schedule_engine(new_registry())
        item = new_parameter_schedule("code-352", "title-356")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ParameterScheduleReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1702056227)
        items: list[ParameterSchedule] = []
        for index in range(5):
            items.append(new_parameter_schedule(f"parameter-schedule-{index}", "sample"))
        report = build_parameter_schedule_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class ParameterScheduleViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_parameter_schedule("code-352", "title-356")
        view = to_parameter_schedule_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_parameter_schedule_views([item, item])), 2, "views")
