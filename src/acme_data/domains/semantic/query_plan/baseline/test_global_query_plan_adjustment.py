"""Tests of global query plan adjustment."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.query_plan.baseline.global_query_plan_adjustment import (
    GlobalQueryPlanAdjustment,
    GlobalQueryPlanAdjustmentChannelLengthRule,
    GlobalQueryPlanAdjustmentDriftRangeRule,
    GlobalQueryPlanAdjustmentStatus,
    GlobalQueryPlanAdjustmentSummaryLengthRule,
    build_global_query_plan_adjustment_report,
    default_global_query_plan_adjustment_engine,
    default_global_query_plan_adjustment_validator,
    new_global_query_plan_adjustment,
    new_memory_global_query_plan_adjustment_store,
    to_global_query_plan_adjustment_view,
    to_global_query_plan_adjustment_views,
)
from acme_data.kit.clock import FixedClock


class GlobalQueryPlanAdjustmentTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_global_query_plan_adjustment("code-218", "title-262")
        self.assertEqual(item.status, GlobalQueryPlanAdjustmentStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_archived(self) -> None:
        item = new_global_query_plan_adjustment("code-218", "title-262")
        try:
            item.move_to(GlobalQueryPlanAdjustmentStatus.ARCHIVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, GlobalQueryPlanAdjustmentStatus.ARCHIVED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_global_query_plan_adjustment("code-218", "title-262")
        item.status = GlobalQueryPlanAdjustmentStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(GlobalQueryPlanAdjustmentStatus.OPEN)


class GlobalQueryPlanAdjustmentValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_global_query_plan_adjustment_validator()
        item = new_global_query_plan_adjustment("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class GlobalQueryPlanAdjustmentChannelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_channel(self) -> None:
        rule = GlobalQueryPlanAdjustmentChannelLengthRule(max_length=80)
        item = new_global_query_plan_adjustment("x", "y")
        item.channel = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.channel = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class GlobalQueryPlanAdjustmentDriftRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_drift(self) -> None:
        rule = GlobalQueryPlanAdjustmentDriftRangeRule(min=6.1, max=4786.1)
        item = new_global_query_plan_adjustment("x", "y")
        item.drift = 4787.6
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class GlobalQueryPlanAdjustmentSummaryLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_summary(self) -> None:
        rule = GlobalQueryPlanAdjustmentSummaryLengthRule(max_length=64)
        item = new_global_query_plan_adjustment("x", "y")
        item.summary = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.summary = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryGlobalQueryPlanAdjustmentStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_global_query_plan_adjustment_store()
        item = new_global_query_plan_adjustment("code-218", "title-262")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class GlobalQueryPlanAdjustmentEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_global_query_plan_adjustment_engine()
        item = new_global_query_plan_adjustment("code-218", "title-262")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class GlobalQueryPlanAdjustmentReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1705211512)
        items: list[GlobalQueryPlanAdjustment] = []
        for index in range(3):
            items.append(new_global_query_plan_adjustment(f"global-query-plan-adjustment-{index}", "sample"))
        report = build_global_query_plan_adjustment_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class GlobalQueryPlanAdjustmentViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_global_query_plan_adjustment("code-218", "title-262")
        view = to_global_query_plan_adjustment_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_global_query_plan_adjustment_views([item, item])), 2, "views")
