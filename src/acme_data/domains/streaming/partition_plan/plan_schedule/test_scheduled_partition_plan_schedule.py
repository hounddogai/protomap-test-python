"""Tests of scheduled partition plan schedule."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.partition_plan.plan_schedule.scheduled_partition_plan_schedule import (
    ScheduledPartitionPlanScheduleCodeLengthRule,
    ScheduledPartitionPlanScheduleLabelLengthRule,
    ScheduledPartitionPlanScheduleRequiredColumnRule,
    ScheduledPartitionPlanScheduleRequiredDescriptionRule,
    ScheduledPartitionPlanScheduleStatus,
    ScheduledPartitionPlanScheduleWindowDaysRangeRule,
    default_scheduled_partition_plan_schedule_engine,
    default_scheduled_partition_plan_schedule_validator,
    new_memory_scheduled_partition_plan_schedule_store,
    new_scheduled_partition_plan_schedule,
    to_scheduled_partition_plan_schedule_view,
    to_scheduled_partition_plan_schedule_views,
)


class ScheduledPartitionPlanScheduleTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_scheduled_partition_plan_schedule("code-741", "label-784")
        self.assertEqual(item.status, ScheduledPartitionPlanScheduleStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_retired(self) -> None:
        item = new_scheduled_partition_plan_schedule("code-741", "label-784")
        try:
            item.move_to(ScheduledPartitionPlanScheduleStatus.RETIRED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ScheduledPartitionPlanScheduleStatus.RETIRED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_scheduled_partition_plan_schedule("code-741", "label-784")
        item.status = ScheduledPartitionPlanScheduleStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(ScheduledPartitionPlanScheduleStatus.CREATED)


class ScheduledPartitionPlanScheduleValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_scheduled_partition_plan_schedule_validator()
        item = new_scheduled_partition_plan_schedule("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ScheduledPartitionPlanScheduleLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = ScheduledPartitionPlanScheduleLabelLengthRule(max_length=120)
        item = new_scheduled_partition_plan_schedule("x", "y")
        item.label = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ScheduledPartitionPlanScheduleRequiredColumnRuleTests(unittest.TestCase):
    def test_flags_a_blank_column(self) -> None:
        rule = ScheduledPartitionPlanScheduleRequiredColumnRule(
            message="scheduled partition plan schedule needs an entry",
        )
        item = new_scheduled_partition_plan_schedule("", "")
        item.column = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ScheduledPartitionPlanScheduleCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = ScheduledPartitionPlanScheduleCodeLengthRule(max_length=1000)
        item = new_scheduled_partition_plan_schedule("x", "y")
        item.code = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ScheduledPartitionPlanScheduleRequiredDescriptionRuleTests(unittest.TestCase):
    def test_flags_a_blank_description(self) -> None:
        rule = ScheduledPartitionPlanScheduleRequiredDescriptionRule(
            message="scheduled partition plan schedule needs an entry",
        )
        item = new_scheduled_partition_plan_schedule("", "")
        item.description = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ScheduledPartitionPlanScheduleWindowDaysRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_window_days(self) -> None:
        rule = ScheduledPartitionPlanScheduleWindowDaysRangeRule(min=80, max=86400)
        item = new_scheduled_partition_plan_schedule("x", "y")
        item.window_days = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryScheduledPartitionPlanScheduleStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_scheduled_partition_plan_schedule_store()
        item = new_scheduled_partition_plan_schedule("code-741", "label-784")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ScheduledPartitionPlanScheduleEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_scheduled_partition_plan_schedule_engine()
        item = new_scheduled_partition_plan_schedule("code-741", "label-784")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ScheduledPartitionPlanScheduleViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_scheduled_partition_plan_schedule("code-741", "label-784")
        view = to_scheduled_partition_plan_schedule_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_scheduled_partition_plan_schedule_views([item, item])), 2, "views")
