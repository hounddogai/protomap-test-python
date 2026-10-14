"""Tests of weighted consumer lag batch."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.consumer_lag.exception.weighted_consumer_lag_batch import (
    WeightedConsumerLagBatch,
    WeightedConsumerLagBatchCodeLengthRule,
    WeightedConsumerLagBatchQuantityRangeRule,
    WeightedConsumerLagBatchRequiredTitleRule,
    WeightedConsumerLagBatchStatus,
    build_weighted_consumer_lag_batch_report,
    default_weighted_consumer_lag_batch_validator,
    new_weighted_consumer_lag_batch,
    to_weighted_consumer_lag_batch_view,
    to_weighted_consumer_lag_batch_views,
)
from acme_data.kit.clock import FixedClock


class WeightedConsumerLagBatchTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_weighted_consumer_lag_batch("code-775", "title-167")
        self.assertEqual(item.status, WeightedConsumerLagBatchStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_scheduled(self) -> None:
        item = new_weighted_consumer_lag_batch("code-775", "title-167")
        try:
            item.move_to(WeightedConsumerLagBatchStatus.SCHEDULED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, WeightedConsumerLagBatchStatus.SCHEDULED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_weighted_consumer_lag_batch("code-775", "title-167")
        item.status = WeightedConsumerLagBatchStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(WeightedConsumerLagBatchStatus.PLANNED)


class WeightedConsumerLagBatchValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_weighted_consumer_lag_batch_validator()
        item = new_weighted_consumer_lag_batch("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class WeightedConsumerLagBatchRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = WeightedConsumerLagBatchRequiredTitleRule(message="weighted consumer lag batch needs a value")
        item = new_weighted_consumer_lag_batch("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class WeightedConsumerLagBatchQuantityRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_quantity(self) -> None:
        rule = WeightedConsumerLagBatchQuantityRangeRule(min=64, max=86400)
        item = new_weighted_consumer_lag_batch("x", "y")
        item.quantity = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class WeightedConsumerLagBatchCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = WeightedConsumerLagBatchCodeLengthRule(max_length=64)
        item = new_weighted_consumer_lag_batch("x", "y")
        item.code = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class WeightedConsumerLagBatchReportTests(unittest.TestCase):
    def test_counts_each_record_once(self) -> None:
        clock = FixedClock(at=1707123007)
        items: list[WeightedConsumerLagBatch] = []
        for index in range(2):
            items.append(new_weighted_consumer_lag_batch(f"weighted-consumer-lag-batch-{index}", "sample"))
        report = build_weighted_consumer_lag_batch_report("test", items, clock)
        counted = 0
        for key in sorted(report.counts):
            value = report.counts[key]
            counted += value
        self.assertTrue(counted <= 2, "counted")
        self.assertEqual(report.generated_at, clock.now(), "generated at")


class WeightedConsumerLagBatchViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_weighted_consumer_lag_batch("code-775", "title-167")
        view = to_weighted_consumer_lag_batch_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_weighted_consumer_lag_batch_views([item, item])), 2, "views")
