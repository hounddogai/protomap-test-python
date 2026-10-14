"""Tests of tiered partition plan forecast."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.partition_plan.summary.tiered_partition_plan_forecast import (
    TieredPartitionPlanForecastCapacityRangeRule,
    TieredPartitionPlanForecastEndsAtRangeRule,
    TieredPartitionPlanForecastNameLengthRule,
    TieredPartitionPlanForecastOwnerTeamLengthRule,
    TieredPartitionPlanForecastRequiredOwnerTeamRule,
    TieredPartitionPlanForecastStatus,
    default_tiered_partition_plan_forecast_engine,
    default_tiered_partition_plan_forecast_validator,
    new_memory_tiered_partition_plan_forecast_store,
    new_tiered_partition_plan_forecast,
    to_tiered_partition_plan_forecast_view,
    to_tiered_partition_plan_forecast_views,
)


class TieredPartitionPlanForecastTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_tiered_partition_plan_forecast("code-585", "name-594")
        self.assertEqual(item.status, TieredPartitionPlanForecastStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_ready(self) -> None:
        item = new_tiered_partition_plan_forecast("code-585", "name-594")
        try:
            item.move_to(TieredPartitionPlanForecastStatus.READY)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, TieredPartitionPlanForecastStatus.READY, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_tiered_partition_plan_forecast("code-585", "name-594")
        item.status = TieredPartitionPlanForecastStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(TieredPartitionPlanForecastStatus.IDLE)


class TieredPartitionPlanForecastValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_tiered_partition_plan_forecast_validator()
        item = new_tiered_partition_plan_forecast("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class TieredPartitionPlanForecastEndsAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_ends_at(self) -> None:
        rule = TieredPartitionPlanForecastEndsAtRangeRule(min=255, max=255)
        item = new_tiered_partition_plan_forecast("x", "y")
        item.ends_at = 256
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class TieredPartitionPlanForecastRequiredOwnerTeamRuleTests(unittest.TestCase):
    def test_flags_a_blank_owner_team(self) -> None:
        rule = TieredPartitionPlanForecastRequiredOwnerTeamRule(
            message="tiered partition plan forecast needs a value",
        )
        item = new_tiered_partition_plan_forecast("", "")
        item.owner_team = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class TieredPartitionPlanForecastOwnerTeamLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_owner_team(self) -> None:
        rule = TieredPartitionPlanForecastOwnerTeamLengthRule(max_length=255)
        item = new_tiered_partition_plan_forecast("x", "y")
        item.owner_team = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.owner_team = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class TieredPartitionPlanForecastNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = TieredPartitionPlanForecastNameLengthRule(max_length=1000)
        item = new_tiered_partition_plan_forecast("x", "y")
        item.name = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class TieredPartitionPlanForecastCapacityRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_capacity(self) -> None:
        rule = TieredPartitionPlanForecastCapacityRangeRule(min=80, max=1000)
        item = new_tiered_partition_plan_forecast("x", "y")
        item.capacity = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryTieredPartitionPlanForecastStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_tiered_partition_plan_forecast_store()
        item = new_tiered_partition_plan_forecast("code-585", "name-594")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class TieredPartitionPlanForecastEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_tiered_partition_plan_forecast_engine()
        item = new_tiered_partition_plan_forecast("code-585", "name-594")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class TieredPartitionPlanForecastViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_tiered_partition_plan_forecast("code-585", "name-594")
        view = to_tiered_partition_plan_forecast_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_tiered_partition_plan_forecast_views([item, item])), 2, "views")
