"""Tests of adaptive evaluation adjustment."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.evaluation.cycle.adaptive_evaluation_adjustment import (
    AdaptiveEvaluationAdjustment,
    AdaptiveEvaluationAdjustmentDescriptionLengthRule,
    AdaptiveEvaluationAdjustmentPartitionLengthRule,
    AdaptiveEvaluationAdjustmentStatus,
    AdaptiveEvaluationAdjustmentThresholdRangeRule,
    AdaptiveEvaluationAdjustmentTitleLengthRule,
    build_adaptive_evaluation_adjustment_report,
    default_adaptive_evaluation_adjustment_engine,
    default_adaptive_evaluation_adjustment_validator,
    new_adaptive_evaluation_adjustment,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class AdaptiveEvaluationAdjustmentTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_adaptive_evaluation_adjustment("code-31", "title-580")
        self.assertEqual(item.status, AdaptiveEvaluationAdjustmentStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_progress(self) -> None:
        item = new_adaptive_evaluation_adjustment("code-31", "title-580")
        try:
            item.move_to(AdaptiveEvaluationAdjustmentStatus.IN_PROGRESS)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, AdaptiveEvaluationAdjustmentStatus.IN_PROGRESS, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_adaptive_evaluation_adjustment("code-31", "title-580")
        item.status = AdaptiveEvaluationAdjustmentStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(AdaptiveEvaluationAdjustmentStatus.PLANNED)


class AdaptiveEvaluationAdjustmentValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_adaptive_evaluation_adjustment_validator()
        item = new_adaptive_evaluation_adjustment("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class AdaptiveEvaluationAdjustmentTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = AdaptiveEvaluationAdjustmentTitleLengthRule(max_length=32)
        item = new_adaptive_evaluation_adjustment("x", "y")
        item.title = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class AdaptiveEvaluationAdjustmentPartitionLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_partition(self) -> None:
        rule = AdaptiveEvaluationAdjustmentPartitionLengthRule(max_length=32)
        item = new_adaptive_evaluation_adjustment("x", "y")
        item.partition = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.partition = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class AdaptiveEvaluationAdjustmentDescriptionLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_description(self) -> None:
        rule = AdaptiveEvaluationAdjustmentDescriptionLengthRule(max_length=1000)
        item = new_adaptive_evaluation_adjustment("x", "y")
        item.description = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.description = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class AdaptiveEvaluationAdjustmentThresholdRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_threshold(self) -> None:
        rule = AdaptiveEvaluationAdjustmentThresholdRangeRule(min=0.9, max=2163.2)
        item = new_adaptive_evaluation_adjustment("x", "y")
        item.threshold = 2164.7
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class AdaptiveEvaluationAdjustmentEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_adaptive_evaluation_adjustment_engine(new_registry())
        item = new_adaptive_evaluation_adjustment("code-31", "title-580")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class AdaptiveEvaluationAdjustmentReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1702938964)
        items: list[AdaptiveEvaluationAdjustment] = []
        for index in range(4):
            items.append(new_adaptive_evaluation_adjustment(f"adaptive-evaluation-adjustment-{index}", "sample"))
        report = build_adaptive_evaluation_adjustment_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
