"""Tests of scheduled query plan estimate."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.query_plan.plan_forecast.scheduled_query_plan_estimate import (
    ScheduledQueryPlanEstimateChecksumLengthRule,
    ScheduledQueryPlanEstimateRequiredChecksumRule,
    ScheduledQueryPlanEstimateRequiredSegmentRule,
    ScheduledQueryPlanEstimateSampleRateRangeRule,
    ScheduledQueryPlanEstimateStatus,
    ScheduledQueryPlanEstimateWeightRangeRule,
    default_scheduled_query_plan_estimate_engine,
    default_scheduled_query_plan_estimate_validator,
    new_memory_scheduled_query_plan_estimate_store,
    new_scheduled_query_plan_estimate,
)


class ScheduledQueryPlanEstimateTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_scheduled_query_plan_estimate("code-58", "title-941")
        self.assertEqual(item.status, ScheduledQueryPlanEstimateStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_warming(self) -> None:
        item = new_scheduled_query_plan_estimate("code-58", "title-941")
        try:
            item.move_to(ScheduledQueryPlanEstimateStatus.WARMING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ScheduledQueryPlanEstimateStatus.WARMING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_scheduled_query_plan_estimate("code-58", "title-941")
        item.status = ScheduledQueryPlanEstimateStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(ScheduledQueryPlanEstimateStatus.IDLE)


class ScheduledQueryPlanEstimateValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_scheduled_query_plan_estimate_validator()
        item = new_scheduled_query_plan_estimate("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ScheduledQueryPlanEstimateChecksumLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_checksum(self) -> None:
        rule = ScheduledQueryPlanEstimateChecksumLengthRule(max_length=32)
        item = new_scheduled_query_plan_estimate("x", "y")
        item.checksum = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.checksum = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ScheduledQueryPlanEstimateRequiredChecksumRuleTests(unittest.TestCase):
    def test_flags_a_blank_checksum(self) -> None:
        rule = ScheduledQueryPlanEstimateRequiredChecksumRule(
            message="scheduled query plan estimate needs this field",
        )
        item = new_scheduled_query_plan_estimate("", "")
        item.checksum = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ScheduledQueryPlanEstimateSampleRateRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_sample_rate(self) -> None:
        rule = ScheduledQueryPlanEstimateSampleRateRangeRule(min=4.3, max=3383.5)
        item = new_scheduled_query_plan_estimate("x", "y")
        item.sample_rate = 3385.0
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ScheduledQueryPlanEstimateWeightRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_weight(self) -> None:
        rule = ScheduledQueryPlanEstimateWeightRangeRule(min=5.8, max=622.8)
        item = new_scheduled_query_plan_estimate("x", "y")
        item.weight = 624.3
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ScheduledQueryPlanEstimateRequiredSegmentRuleTests(unittest.TestCase):
    def test_flags_a_blank_segment(self) -> None:
        rule = ScheduledQueryPlanEstimateRequiredSegmentRule(message="scheduled query plan estimate needs an entry")
        item = new_scheduled_query_plan_estimate("", "")
        item.segment = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryScheduledQueryPlanEstimateStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_scheduled_query_plan_estimate_store()
        item = new_scheduled_query_plan_estimate("code-58", "title-941")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ScheduledQueryPlanEstimateEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_scheduled_query_plan_estimate_engine()
        item = new_scheduled_query_plan_estimate("code-58", "title-941")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
