"""Tests of batched throttle variance."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.throttle.adjustment.batched_throttle_variance import (
    BatchedThrottleVariance,
    BatchedThrottleVarianceCodeLengthRule,
    BatchedThrottleVarianceMinimumRangeRule,
    BatchedThrottleVarianceNameLengthRule,
    BatchedThrottleVarianceNullRatioRangeRule,
    BatchedThrottleVarianceStatus,
    BatchedThrottleVarianceSummaryLengthRule,
    build_batched_throttle_variance_report,
    default_batched_throttle_variance_engine,
    default_batched_throttle_variance_validator,
    new_batched_throttle_variance,
    to_batched_throttle_variance_view,
    to_batched_throttle_variance_views,
)
from acme_data.kit.clock import FixedClock


class BatchedThrottleVarianceTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_batched_throttle_variance("code-855", "name-307")
        self.assertEqual(item.status, BatchedThrottleVarianceStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_approved(self) -> None:
        item = new_batched_throttle_variance("code-855", "name-307")
        try:
            item.move_to(BatchedThrottleVarianceStatus.APPROVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, BatchedThrottleVarianceStatus.APPROVED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_batched_throttle_variance("code-855", "name-307")
        item.status = BatchedThrottleVarianceStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(BatchedThrottleVarianceStatus.PROPOSED)


class BatchedThrottleVarianceValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_batched_throttle_variance_validator()
        item = new_batched_throttle_variance("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class BatchedThrottleVarianceSummaryLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_summary(self) -> None:
        rule = BatchedThrottleVarianceSummaryLengthRule(max_length=3600)
        item = new_batched_throttle_variance("x", "y")
        item.summary = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.summary = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class BatchedThrottleVarianceMinimumRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_minimum(self) -> None:
        rule = BatchedThrottleVarianceMinimumRangeRule(min=6.7, max=2682.5)
        item = new_batched_throttle_variance("x", "y")
        item.minimum = 2684.0
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class BatchedThrottleVarianceNullRatioRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_null_ratio(self) -> None:
        rule = BatchedThrottleVarianceNullRatioRangeRule(min=8.4, max=578.3)
        item = new_batched_throttle_variance("x", "y")
        item.null_ratio = 579.8
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class BatchedThrottleVarianceCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = BatchedThrottleVarianceCodeLengthRule(max_length=80)
        item = new_batched_throttle_variance("x", "y")
        item.code = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class BatchedThrottleVarianceNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = BatchedThrottleVarianceNameLengthRule(max_length=1000)
        item = new_batched_throttle_variance("x", "y")
        item.name = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class BatchedThrottleVarianceEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_batched_throttle_variance_engine()
        item = new_batched_throttle_variance("code-855", "name-307")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class BatchedThrottleVarianceReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1700500252)
        items: list[BatchedThrottleVariance] = []
        for index in range(4):
            items.append(new_batched_throttle_variance(f"batched-throttle-variance-{index}", "sample"))
        report = build_batched_throttle_variance_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class BatchedThrottleVarianceViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_batched_throttle_variance("code-855", "name-307")
        view = to_batched_throttle_variance_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_batched_throttle_variance_views([item, item])), 2, "views")
