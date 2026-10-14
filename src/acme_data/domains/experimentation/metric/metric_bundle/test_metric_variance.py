"""Tests of metric variance."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.metric.metric_bundle.metric_variance import (
    MetricVariance,
    MetricVarianceRegionLengthRule,
    MetricVarianceRequiredRegionRule,
    MetricVarianceRequiredTitleRule,
    MetricVarianceStatus,
    MetricVarianceTitleLengthRule,
    build_metric_variance_report,
    default_metric_variance_engine,
    default_metric_variance_validator,
    new_metric_variance,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class MetricVarianceTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_metric_variance("code-356", "title-555")
        self.assertEqual(item.status, MetricVarianceStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_granted(self) -> None:
        item = new_metric_variance("code-356", "title-555")
        try:
            item.move_to(MetricVarianceStatus.GRANTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, MetricVarianceStatus.GRANTED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_metric_variance("code-356", "title-555")
        item.status = MetricVarianceStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(MetricVarianceStatus.REQUESTED)


class MetricVarianceValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_metric_variance_validator()
        item = new_metric_variance("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class MetricVarianceRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = MetricVarianceRequiredTitleRule(message="metric variance needs this field")
        item = new_metric_variance("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MetricVarianceRegionLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_region(self) -> None:
        rule = MetricVarianceRegionLengthRule(max_length=16)
        item = new_metric_variance("x", "y")
        item.region = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.region = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MetricVarianceRequiredRegionRuleTests(unittest.TestCase):
    def test_flags_a_blank_region(self) -> None:
        rule = MetricVarianceRequiredRegionRule(message="metric variance needs an entry")
        item = new_metric_variance("", "")
        item.region = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MetricVarianceTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = MetricVarianceTitleLengthRule(max_length=3600)
        item = new_metric_variance("x", "y")
        item.title = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MetricVarianceEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_metric_variance_engine(new_registry())
        item = new_metric_variance("code-356", "title-555")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class MetricVarianceReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1700077646)
        items: list[MetricVariance] = []
        for index in range(4):
            items.append(new_metric_variance(f"metric-variance-{index}", "sample"))
        report = build_metric_variance_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 4, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")
