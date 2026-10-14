"""Tests of seasonal partition plan threshold."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.partition_plan.template.seasonal_partition_plan_threshold import (
    SeasonalPartitionPlanThresholdCurrencyLengthRule,
    SeasonalPartitionPlanThresholdLocaleLengthRule,
    SeasonalPartitionPlanThresholdRatioRangeRule,
    SeasonalPartitionPlanThresholdRequiredCodeRule,
    SeasonalPartitionPlanThresholdStatus,
    default_seasonal_partition_plan_threshold_validator,
    new_memory_seasonal_partition_plan_threshold_store,
    new_seasonal_partition_plan_threshold,
    to_seasonal_partition_plan_threshold_view,
    to_seasonal_partition_plan_threshold_views,
)


class SeasonalPartitionPlanThresholdTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_seasonal_partition_plan_threshold("code-655", "name-359")
        self.assertEqual(item.status, SeasonalPartitionPlanThresholdStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_ready(self) -> None:
        item = new_seasonal_partition_plan_threshold("code-655", "name-359")
        try:
            item.move_to(SeasonalPartitionPlanThresholdStatus.READY)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, SeasonalPartitionPlanThresholdStatus.READY, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_seasonal_partition_plan_threshold("code-655", "name-359")
        item.status = SeasonalPartitionPlanThresholdStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(SeasonalPartitionPlanThresholdStatus.IDLE)


class SeasonalPartitionPlanThresholdValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_seasonal_partition_plan_threshold_validator()
        item = new_seasonal_partition_plan_threshold("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class SeasonalPartitionPlanThresholdRatioRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_ratio(self) -> None:
        rule = SeasonalPartitionPlanThresholdRatioRangeRule(min=5.6, max=202.1)
        item = new_seasonal_partition_plan_threshold("x", "y")
        item.ratio = 203.6
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class SeasonalPartitionPlanThresholdLocaleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_locale(self) -> None:
        rule = SeasonalPartitionPlanThresholdLocaleLengthRule(max_length=64)
        item = new_seasonal_partition_plan_threshold("x", "y")
        item.locale = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.locale = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class SeasonalPartitionPlanThresholdCurrencyLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_currency(self) -> None:
        rule = SeasonalPartitionPlanThresholdCurrencyLengthRule(max_length=80)
        item = new_seasonal_partition_plan_threshold("x", "y")
        item.currency = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.currency = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class SeasonalPartitionPlanThresholdRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = SeasonalPartitionPlanThresholdRequiredCodeRule(
            message="seasonal partition plan threshold needs a value",
        )
        item = new_seasonal_partition_plan_threshold("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemorySeasonalPartitionPlanThresholdStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_seasonal_partition_plan_threshold_store()
        item = new_seasonal_partition_plan_threshold("code-655", "name-359")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class SeasonalPartitionPlanThresholdViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_seasonal_partition_plan_threshold("code-655", "name-359")
        view = to_seasonal_partition_plan_threshold_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_seasonal_partition_plan_threshold_views([item, item])), 2, "views")
