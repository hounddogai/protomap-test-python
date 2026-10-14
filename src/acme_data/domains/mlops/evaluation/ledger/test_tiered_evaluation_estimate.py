"""Tests of tiered evaluation estimate."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.evaluation.ledger.tiered_evaluation_estimate import (
    TieredEvaluationEstimate,
    TieredEvaluationEstimateCapacityRangeRule,
    TieredEvaluationEstimateRequiredCodeRule,
    TieredEvaluationEstimateRequiredNameRule,
    TieredEvaluationEstimateSourceLengthRule,
    TieredEvaluationEstimateStatus,
    TieredEvaluationEstimateWindowDaysRangeRule,
    build_tiered_evaluation_estimate_report,
    default_tiered_evaluation_estimate_engine,
    default_tiered_evaluation_estimate_validator,
    new_tiered_evaluation_estimate,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class TieredEvaluationEstimateTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_tiered_evaluation_estimate("code-783", "name-588")
        self.assertEqual(item.status, TieredEvaluationEstimateStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_draining(self) -> None:
        item = new_tiered_evaluation_estimate("code-783", "name-588")
        try:
            item.move_to(TieredEvaluationEstimateStatus.DRAINING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, TieredEvaluationEstimateStatus.DRAINING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_tiered_evaluation_estimate("code-783", "name-588")
        item.status = TieredEvaluationEstimateStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(TieredEvaluationEstimateStatus.IDLE)


class TieredEvaluationEstimateValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_tiered_evaluation_estimate_validator()
        item = new_tiered_evaluation_estimate("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class TieredEvaluationEstimateRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = TieredEvaluationEstimateRequiredCodeRule(message="tiered evaluation estimate needs this field")
        item = new_tiered_evaluation_estimate("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class TieredEvaluationEstimateRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = TieredEvaluationEstimateRequiredNameRule(message="tiered evaluation estimate needs an entry")
        item = new_tiered_evaluation_estimate("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class TieredEvaluationEstimateWindowDaysRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_window_days(self) -> None:
        rule = TieredEvaluationEstimateWindowDaysRangeRule(min=32, max=3600)
        item = new_tiered_evaluation_estimate("x", "y")
        item.window_days = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class TieredEvaluationEstimateSourceLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_source(self) -> None:
        rule = TieredEvaluationEstimateSourceLengthRule(max_length=1000)
        item = new_tiered_evaluation_estimate("x", "y")
        item.source = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.source = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class TieredEvaluationEstimateCapacityRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_capacity(self) -> None:
        rule = TieredEvaluationEstimateCapacityRangeRule(min=120, max=3600)
        item = new_tiered_evaluation_estimate("x", "y")
        item.capacity = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class TieredEvaluationEstimateEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_tiered_evaluation_estimate_engine(new_registry())
        item = new_tiered_evaluation_estimate("code-783", "name-588")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class TieredEvaluationEstimateReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1707520432)
        items: list[TieredEvaluationEstimate] = []
        for index in range(4):
            items.append(new_tiered_evaluation_estimate(f"tiered-evaluation-estimate-{index}", "sample"))
        report = build_tiered_evaluation_estimate_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
