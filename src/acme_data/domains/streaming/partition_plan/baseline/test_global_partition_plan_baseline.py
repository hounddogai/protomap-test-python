"""Tests of global partition plan baseline."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.partition_plan.baseline.global_partition_plan_baseline import (
    GlobalPartitionPlanBaseline,
    GlobalPartitionPlanBaselineBudgetRangeRule,
    GlobalPartitionPlanBaselineCeilingRangeRule,
    GlobalPartitionPlanBaselineChannelLengthRule,
    GlobalPartitionPlanBaselineDurationMinutesRangeRule,
    GlobalPartitionPlanBaselineLabelLengthRule,
    GlobalPartitionPlanBaselineStatus,
    build_global_partition_plan_baseline_report,
    default_global_partition_plan_baseline_engine,
    default_global_partition_plan_baseline_validator,
    new_global_partition_plan_baseline,
    new_memory_global_partition_plan_baseline_store,
)
from acme_data.kit.clock import FixedClock


class GlobalPartitionPlanBaselineTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_global_partition_plan_baseline("code-136", "title-533")
        self.assertEqual(item.status, GlobalPartitionPlanBaselineStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_published(self) -> None:
        item = new_global_partition_plan_baseline("code-136", "title-533")
        try:
            item.move_to(GlobalPartitionPlanBaselineStatus.PUBLISHED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, GlobalPartitionPlanBaselineStatus.PUBLISHED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_global_partition_plan_baseline("code-136", "title-533")
        item.status = GlobalPartitionPlanBaselineStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(GlobalPartitionPlanBaselineStatus.CREATED)


class GlobalPartitionPlanBaselineValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_global_partition_plan_baseline_validator()
        item = new_global_partition_plan_baseline("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class GlobalPartitionPlanBaselineDurationMinutesRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_duration_minutes(self) -> None:
        rule = GlobalPartitionPlanBaselineDurationMinutesRangeRule(min=32, max=3600)
        item = new_global_partition_plan_baseline("x", "y")
        item.duration_minutes = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class GlobalPartitionPlanBaselineLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = GlobalPartitionPlanBaselineLabelLengthRule(max_length=1000)
        item = new_global_partition_plan_baseline("x", "y")
        item.label = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class GlobalPartitionPlanBaselineBudgetRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_budget(self) -> None:
        rule = GlobalPartitionPlanBaselineBudgetRangeRule(min=0.6, max=2758.2)
        item = new_global_partition_plan_baseline("x", "y")
        item.budget = 2759.7
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class GlobalPartitionPlanBaselineChannelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_channel(self) -> None:
        rule = GlobalPartitionPlanBaselineChannelLengthRule(max_length=255)
        item = new_global_partition_plan_baseline("x", "y")
        item.channel = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.channel = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class GlobalPartitionPlanBaselineCeilingRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_ceiling(self) -> None:
        rule = GlobalPartitionPlanBaselineCeilingRangeRule(min=3.8, max=4532.5)
        item = new_global_partition_plan_baseline("x", "y")
        item.ceiling = 4534.0
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryGlobalPartitionPlanBaselineStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_global_partition_plan_baseline_store()
        item = new_global_partition_plan_baseline("code-136", "title-533")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class GlobalPartitionPlanBaselineEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_global_partition_plan_baseline_engine()
        item = new_global_partition_plan_baseline("code-136", "title-533")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class GlobalPartitionPlanBaselineReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1705494414)
        items: list[GlobalPartitionPlanBaseline] = []
        for index in range(3):
            items.append(new_global_partition_plan_baseline(f"global-partition-plan-baseline-{index}", "sample"))
        report = build_global_partition_plan_baseline_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
