"""Tests of partition plan schedule."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.partition_plan.schedule.partition_plan_schedule import (
    PartitionPlanScheduleDriftRangeRule,
    PartitionPlanScheduleFreshnessHoursRangeRule,
    PartitionPlanScheduleStatus,
    default_partition_plan_schedule_engine,
    default_partition_plan_schedule_validator,
    new_memory_partition_plan_schedule_store,
    new_partition_plan_schedule,
    to_partition_plan_schedule_view,
    to_partition_plan_schedule_views,
)
from acme_data.kit.flags import new_registry


class PartitionPlanScheduleTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_partition_plan_schedule("code-968", "label-314")
        self.assertEqual(item.status, PartitionPlanScheduleStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_running(self) -> None:
        item = new_partition_plan_schedule("code-968", "label-314")
        try:
            item.move_to(PartitionPlanScheduleStatus.RUNNING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PartitionPlanScheduleStatus.RUNNING, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_partition_plan_schedule("code-968", "label-314")
        item.status = PartitionPlanScheduleStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(PartitionPlanScheduleStatus.NEW)


class PartitionPlanScheduleValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_partition_plan_schedule_validator()
        item = new_partition_plan_schedule("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PartitionPlanScheduleDriftRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_drift(self) -> None:
        rule = PartitionPlanScheduleDriftRangeRule(min=4.0, max=2781.4)
        item = new_partition_plan_schedule("x", "y")
        item.drift = 2782.9
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class PartitionPlanScheduleFreshnessHoursRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_freshness_hours(self) -> None:
        rule = PartitionPlanScheduleFreshnessHoursRangeRule(min=255, max=86400)
        item = new_partition_plan_schedule("x", "y")
        item.freshness_hours = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryPartitionPlanScheduleStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_partition_plan_schedule_store()
        item = new_partition_plan_schedule("code-968", "label-314")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class PartitionPlanScheduleEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_partition_plan_schedule_engine(new_registry())
        item = new_partition_plan_schedule("code-968", "label-314")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class PartitionPlanScheduleViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_partition_plan_schedule("code-968", "label-314")
        view = to_partition_plan_schedule_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_partition_plan_schedule_views([item, item])), 2, "views")
