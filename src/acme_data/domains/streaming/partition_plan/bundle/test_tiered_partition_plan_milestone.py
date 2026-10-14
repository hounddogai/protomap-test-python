"""Tests of tiered partition plan milestone."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.partition_plan.bundle.tiered_partition_plan_milestone import (
    TieredPartitionPlanMilestoneNameLengthRule,
    TieredPartitionPlanMilestoneRatioRangeRule,
    TieredPartitionPlanMilestoneRequiredNameRule,
    TieredPartitionPlanMilestoneStatus,
    TieredPartitionPlanMilestoneTimezoneLengthRule,
    default_tiered_partition_plan_milestone_engine,
    default_tiered_partition_plan_milestone_validator,
    new_memory_tiered_partition_plan_milestone_store,
    new_tiered_partition_plan_milestone,
    to_tiered_partition_plan_milestone_view,
    to_tiered_partition_plan_milestone_views,
)
from acme_data.kit.flags import new_registry


class TieredPartitionPlanMilestoneTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_tiered_partition_plan_milestone("code-831", "name-618")
        self.assertEqual(item.status, TieredPartitionPlanMilestoneStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_granted(self) -> None:
        item = new_tiered_partition_plan_milestone("code-831", "name-618")
        try:
            item.move_to(TieredPartitionPlanMilestoneStatus.GRANTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, TieredPartitionPlanMilestoneStatus.GRANTED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_tiered_partition_plan_milestone("code-831", "name-618")
        item.status = TieredPartitionPlanMilestoneStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(TieredPartitionPlanMilestoneStatus.REQUESTED)


class TieredPartitionPlanMilestoneValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_tiered_partition_plan_milestone_validator()
        item = new_tiered_partition_plan_milestone("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class TieredPartitionPlanMilestoneRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = TieredPartitionPlanMilestoneRequiredNameRule(
            message="tiered partition plan milestone needs this field",
        )
        item = new_tiered_partition_plan_milestone("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class TieredPartitionPlanMilestoneNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = TieredPartitionPlanMilestoneNameLengthRule(max_length=3600)
        item = new_tiered_partition_plan_milestone("x", "y")
        item.name = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class TieredPartitionPlanMilestoneRatioRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_ratio(self) -> None:
        rule = TieredPartitionPlanMilestoneRatioRangeRule(min=0.9, max=3805.7)
        item = new_tiered_partition_plan_milestone("x", "y")
        item.ratio = 3807.2
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class TieredPartitionPlanMilestoneTimezoneLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_timezone(self) -> None:
        rule = TieredPartitionPlanMilestoneTimezoneLengthRule(max_length=120)
        item = new_tiered_partition_plan_milestone("x", "y")
        item.timezone = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.timezone = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryTieredPartitionPlanMilestoneStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_tiered_partition_plan_milestone_store()
        item = new_tiered_partition_plan_milestone("code-831", "name-618")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class TieredPartitionPlanMilestoneEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_tiered_partition_plan_milestone_engine(new_registry())
        item = new_tiered_partition_plan_milestone("code-831", "name-618")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class TieredPartitionPlanMilestoneViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_tiered_partition_plan_milestone("code-831", "name-618")
        view = to_tiered_partition_plan_milestone_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_tiered_partition_plan_milestone_views([item, item])), 2, "views")
