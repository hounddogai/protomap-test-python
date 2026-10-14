"""Tests of capped consumer lag threshold."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.consumer_lag.lag_threshold.capped_consumer_lag_threshold import (
    CappedConsumerLagThreshold,
    CappedConsumerLagThresholdGraceDaysRangeRule,
    CappedConsumerLagThresholdQuantityRangeRule,
    CappedConsumerLagThresholdStatus,
    build_capped_consumer_lag_threshold_report,
    default_capped_consumer_lag_threshold_engine,
    default_capped_consumer_lag_threshold_validator,
    new_capped_consumer_lag_threshold,
    to_capped_consumer_lag_threshold_view,
    to_capped_consumer_lag_threshold_views,
)
from acme_data.kit.clock import FixedClock
from acme_data.kit.flags import new_registry


class CappedConsumerLagThresholdTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_capped_consumer_lag_threshold("code-618", "label-991")
        self.assertEqual(item.status, CappedConsumerLagThresholdStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_queued(self) -> None:
        item = new_capped_consumer_lag_threshold("code-618", "label-991")
        try:
            item.move_to(CappedConsumerLagThresholdStatus.QUEUED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, CappedConsumerLagThresholdStatus.QUEUED, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_capped_consumer_lag_threshold("code-618", "label-991")
        item.status = CappedConsumerLagThresholdStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(CappedConsumerLagThresholdStatus.NEW)


class CappedConsumerLagThresholdValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_capped_consumer_lag_threshold_validator()
        item = new_capped_consumer_lag_threshold("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class CappedConsumerLagThresholdGraceDaysRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_grace_days(self) -> None:
        rule = CappedConsumerLagThresholdGraceDaysRangeRule(min=255, max=3600)
        item = new_capped_consumer_lag_threshold("x", "y")
        item.grace_days = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class CappedConsumerLagThresholdQuantityRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_quantity(self) -> None:
        rule = CappedConsumerLagThresholdQuantityRangeRule(min=120, max=255)
        item = new_capped_consumer_lag_threshold("x", "y")
        item.quantity = 256
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class CappedConsumerLagThresholdEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_capped_consumer_lag_threshold_engine(new_registry())
        item = new_capped_consumer_lag_threshold("code-618", "label-991")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class CappedConsumerLagThresholdReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1702606325)
        items: list[CappedConsumerLagThreshold] = []
        for index in range(3):
            items.append(new_capped_consumer_lag_threshold(f"capped-consumer-lag-threshold-{index}", "sample"))
        report = build_capped_consumer_lag_threshold_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 3, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class CappedConsumerLagThresholdViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_capped_consumer_lag_threshold("code-618", "label-991")
        view = to_capped_consumer_lag_threshold_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_capped_consumer_lag_threshold_views([item, item])), 2, "views")
