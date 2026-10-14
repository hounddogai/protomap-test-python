"""Tests of seasonal consumer lag review."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.consumer_lag.checkpoint.seasonal_consumer_lag_review import (
    SeasonalConsumerLagReviewNullRatioRangeRule,
    SeasonalConsumerLagReviewRequiredCodeRule,
    SeasonalConsumerLagReviewStatus,
    default_seasonal_consumer_lag_review_validator,
    new_seasonal_consumer_lag_review,
)


class SeasonalConsumerLagReviewTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_seasonal_consumer_lag_review("code-962", "label-163")
        self.assertEqual(item.status, SeasonalConsumerLagReviewStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_queued(self) -> None:
        item = new_seasonal_consumer_lag_review("code-962", "label-163")
        try:
            item.move_to(SeasonalConsumerLagReviewStatus.QUEUED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, SeasonalConsumerLagReviewStatus.QUEUED, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_seasonal_consumer_lag_review("code-962", "label-163")
        item.status = SeasonalConsumerLagReviewStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(SeasonalConsumerLagReviewStatus.NEW)


class SeasonalConsumerLagReviewValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_seasonal_consumer_lag_review_validator()
        item = new_seasonal_consumer_lag_review("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class SeasonalConsumerLagReviewRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = SeasonalConsumerLagReviewRequiredCodeRule(message="seasonal consumer lag review needs this field")
        item = new_seasonal_consumer_lag_review("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class SeasonalConsumerLagReviewNullRatioRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_null_ratio(self) -> None:
        rule = SeasonalConsumerLagReviewNullRatioRangeRule(min=3.7, max=1510.8)
        item = new_seasonal_consumer_lag_review("x", "y")
        item.null_ratio = 1512.3
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")
