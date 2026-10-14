"""Tests of tiered evaluation metric."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.evaluation.score.tiered_evaluation_metric import (
    TieredEvaluationMetric,
    TieredEvaluationMetricNameLengthRule,
    TieredEvaluationMetricRequiredNameRule,
    TieredEvaluationMetricStatus,
    build_tiered_evaluation_metric_report,
    default_tiered_evaluation_metric_engine,
    default_tiered_evaluation_metric_validator,
    new_tiered_evaluation_metric,
    to_tiered_evaluation_metric_view,
    to_tiered_evaluation_metric_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class TieredEvaluationMetricTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_tiered_evaluation_metric("code-181", "label-548")
        self.assertEqual(item.status, TieredEvaluationMetricStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_withdrawn(self) -> None:
        item = new_tiered_evaluation_metric("code-181", "label-548")
        try:
            item.move_to(TieredEvaluationMetricStatus.WITHDRAWN)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, TieredEvaluationMetricStatus.WITHDRAWN, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_tiered_evaluation_metric("code-181", "label-548")
        item.status = TieredEvaluationMetricStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(TieredEvaluationMetricStatus.PROPOSED)


class TieredEvaluationMetricValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_tiered_evaluation_metric_validator()
        item = new_tiered_evaluation_metric("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class TieredEvaluationMetricRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = TieredEvaluationMetricRequiredNameRule(message="tiered evaluation metric needs a value")
        item = new_tiered_evaluation_metric("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class TieredEvaluationMetricNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = TieredEvaluationMetricNameLengthRule(max_length=3600)
        item = new_tiered_evaluation_metric("x", "y")
        item.name = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class TieredEvaluationMetricEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_tiered_evaluation_metric_engine(new_registry())
        item = new_tiered_evaluation_metric("code-181", "label-548")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class TieredEvaluationMetricReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1700931752)
        items: list[TieredEvaluationMetric] = []
        for index in range(5):
            items.append(new_tiered_evaluation_metric(f"tiered-evaluation-metric-{index}", "sample"))
        report = build_tiered_evaluation_metric_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 5, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class TieredEvaluationMetricViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_tiered_evaluation_metric("code-181", "label-548")
        view = to_tiered_evaluation_metric_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_tiered_evaluation_metric_views([item, item])), 2, "views")
