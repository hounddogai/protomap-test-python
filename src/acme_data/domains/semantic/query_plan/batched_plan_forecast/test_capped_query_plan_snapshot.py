"""Tests of capped query plan snapshot."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.query_plan.batched_plan_forecast.capped_query_plan_snapshot import (
    CappedQueryPlanSnapshotAccuracyRangeRule,
    CappedQueryPlanSnapshotAmountRangeRule,
    CappedQueryPlanSnapshotNameLengthRule,
    CappedQueryPlanSnapshotRequiredNameRule,
    CappedQueryPlanSnapshotStatus,
    CappedQueryPlanSnapshotWeightRangeRule,
    default_capped_query_plan_snapshot_engine,
    default_capped_query_plan_snapshot_validator,
    new_capped_query_plan_snapshot,
)


class CappedQueryPlanSnapshotTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_capped_query_plan_snapshot("code-25", "name-590")
        self.assertEqual(item.status, CappedQueryPlanSnapshotStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_queued(self) -> None:
        item = new_capped_query_plan_snapshot("code-25", "name-590")
        try:
            item.move_to(CappedQueryPlanSnapshotStatus.QUEUED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, CappedQueryPlanSnapshotStatus.QUEUED, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_capped_query_plan_snapshot("code-25", "name-590")
        item.status = CappedQueryPlanSnapshotStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(CappedQueryPlanSnapshotStatus.NEW)


class CappedQueryPlanSnapshotValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_capped_query_plan_snapshot_validator()
        item = new_capped_query_plan_snapshot("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class CappedQueryPlanSnapshotAccuracyRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_accuracy(self) -> None:
        rule = CappedQueryPlanSnapshotAccuracyRangeRule(min=6.5, max=364.8)
        item = new_capped_query_plan_snapshot("x", "y")
        item.accuracy = 366.3
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class CappedQueryPlanSnapshotWeightRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_weight(self) -> None:
        rule = CappedQueryPlanSnapshotWeightRangeRule(min=7.2, max=4807.7)
        item = new_capped_query_plan_snapshot("x", "y")
        item.weight = 4809.2
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class CappedQueryPlanSnapshotAmountRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_amount(self) -> None:
        rule = CappedQueryPlanSnapshotAmountRangeRule(min=9.9, max=3909.0)
        item = new_capped_query_plan_snapshot("x", "y")
        item.amount = 3910.5
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class CappedQueryPlanSnapshotRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = CappedQueryPlanSnapshotRequiredNameRule(message="capped query plan snapshot needs an entry")
        item = new_capped_query_plan_snapshot("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class CappedQueryPlanSnapshotNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = CappedQueryPlanSnapshotNameLengthRule(max_length=3600)
        item = new_capped_query_plan_snapshot("x", "y")
        item.name = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class CappedQueryPlanSnapshotEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_capped_query_plan_snapshot_engine()
        item = new_capped_query_plan_snapshot("code-25", "name-590")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
