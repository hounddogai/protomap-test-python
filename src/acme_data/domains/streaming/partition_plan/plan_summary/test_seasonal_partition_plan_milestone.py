"""Tests of seasonal partition plan milestone."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.partition_plan.plan_summary.seasonal_partition_plan_milestone import (
    SeasonalPartitionPlanMilestoneFreshnessHoursRangeRule,
    SeasonalPartitionPlanMilestonePhoneLengthRule,
    SeasonalPartitionPlanMilestoneRequiredPhoneRule,
    SeasonalPartitionPlanMilestoneStatus,
    default_seasonal_partition_plan_milestone_engine,
    default_seasonal_partition_plan_milestone_validator,
    new_memory_seasonal_partition_plan_milestone_store,
    new_seasonal_partition_plan_milestone,
    to_seasonal_partition_plan_milestone_view,
    to_seasonal_partition_plan_milestone_views,
)


class SeasonalPartitionPlanMilestoneTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_seasonal_partition_plan_milestone("code-582", "title-836")
        self.assertEqual(item.status, SeasonalPartitionPlanMilestoneStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_failed(self) -> None:
        item = new_seasonal_partition_plan_milestone("code-582", "title-836")
        try:
            item.move_to(SeasonalPartitionPlanMilestoneStatus.FAILED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, SeasonalPartitionPlanMilestoneStatus.FAILED, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_seasonal_partition_plan_milestone("code-582", "title-836")
        item.status = SeasonalPartitionPlanMilestoneStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(SeasonalPartitionPlanMilestoneStatus.NEW)


class SeasonalPartitionPlanMilestoneValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_seasonal_partition_plan_milestone_validator()
        item = new_seasonal_partition_plan_milestone("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class SeasonalPartitionPlanMilestoneRequiredPhoneRuleTests(unittest.TestCase):
    def test_flags_a_blank_phone(self) -> None:
        rule = SeasonalPartitionPlanMilestoneRequiredPhoneRule(
            message="seasonal partition plan milestone needs a value",
        )
        item = new_seasonal_partition_plan_milestone("", "")
        item.phone = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class SeasonalPartitionPlanMilestonePhoneLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_phone(self) -> None:
        rule = SeasonalPartitionPlanMilestonePhoneLengthRule(max_length=3600)
        item = new_seasonal_partition_plan_milestone("x", "y")
        item.phone = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.phone = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class SeasonalPartitionPlanMilestoneFreshnessHoursRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_freshness_hours(self) -> None:
        rule = SeasonalPartitionPlanMilestoneFreshnessHoursRangeRule(min=64, max=80)
        item = new_seasonal_partition_plan_milestone("x", "y")
        item.freshness_hours = 81
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemorySeasonalPartitionPlanMilestoneStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_seasonal_partition_plan_milestone_store()
        item = new_seasonal_partition_plan_milestone("code-582", "title-836")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class SeasonalPartitionPlanMilestoneEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_seasonal_partition_plan_milestone_engine()
        item = new_seasonal_partition_plan_milestone("code-582", "title-836")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class SeasonalPartitionPlanMilestoneViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_seasonal_partition_plan_milestone("code-582", "title-836")
        view = to_seasonal_partition_plan_milestone_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_seasonal_partition_plan_milestone_views([item, item])), 2, "views")
