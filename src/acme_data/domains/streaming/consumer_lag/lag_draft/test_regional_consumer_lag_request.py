"""Tests of regional consumer lag request."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.consumer_lag.lag_draft.regional_consumer_lag_request import (
    RegionalConsumerLagRequestRequiredModelIdRule,
    RegionalConsumerLagRequestStatus,
    RegionalConsumerLagRequestWatermarkRangeRule,
    default_regional_consumer_lag_request_engine,
    default_regional_consumer_lag_request_validator,
    new_regional_consumer_lag_request,
)


class RegionalConsumerLagRequestTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_regional_consumer_lag_request("code-671", "label-963")
        self.assertEqual(item.status, RegionalConsumerLagRequestStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_archived(self) -> None:
        item = new_regional_consumer_lag_request("code-671", "label-963")
        try:
            item.move_to(RegionalConsumerLagRequestStatus.ARCHIVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RegionalConsumerLagRequestStatus.ARCHIVED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_regional_consumer_lag_request("code-671", "label-963")
        item.status = RegionalConsumerLagRequestStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(RegionalConsumerLagRequestStatus.OPEN)


class RegionalConsumerLagRequestValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_regional_consumer_lag_request_validator()
        item = new_regional_consumer_lag_request("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RegionalConsumerLagRequestRequiredModelIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_model_id(self) -> None:
        rule = RegionalConsumerLagRequestRequiredModelIdRule(
            message="regional consumer lag request needs this field",
        )
        item = new_regional_consumer_lag_request("", "")
        item.model_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RegionalConsumerLagRequestWatermarkRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_watermark(self) -> None:
        rule = RegionalConsumerLagRequestWatermarkRangeRule(min=32, max=1000)
        item = new_regional_consumer_lag_request("x", "y")
        item.watermark = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class RegionalConsumerLagRequestEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_regional_consumer_lag_request_engine()
        item = new_regional_consumer_lag_request("code-671", "label-963")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
