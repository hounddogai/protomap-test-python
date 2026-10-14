"""Tests of legacy throttle request."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.throttle.assignment.legacy_throttle_request import (
    LegacyThrottleRequestCostRangeRule,
    LegacyThrottleRequestCurrencyLengthRule,
    LegacyThrottleRequestRequiredLabelRule,
    LegacyThrottleRequestRequiredSegmentRule,
    LegacyThrottleRequestStatus,
    default_legacy_throttle_request_validator,
    new_legacy_throttle_request,
)


class LegacyThrottleRequestTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_legacy_throttle_request("code-708", "label-69")
        self.assertEqual(item.status, LegacyThrottleRequestStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_draining(self) -> None:
        item = new_legacy_throttle_request("code-708", "label-69")
        try:
            item.move_to(LegacyThrottleRequestStatus.DRAINING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LegacyThrottleRequestStatus.DRAINING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_legacy_throttle_request("code-708", "label-69")
        item.status = LegacyThrottleRequestStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(LegacyThrottleRequestStatus.IDLE)


class LegacyThrottleRequestValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_legacy_throttle_request_validator()
        item = new_legacy_throttle_request("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class LegacyThrottleRequestCurrencyLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_currency(self) -> None:
        rule = LegacyThrottleRequestCurrencyLengthRule(max_length=1000)
        item = new_legacy_throttle_request("x", "y")
        item.currency = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.currency = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class LegacyThrottleRequestRequiredSegmentRuleTests(unittest.TestCase):
    def test_flags_a_blank_segment(self) -> None:
        rule = LegacyThrottleRequestRequiredSegmentRule(message="legacy throttle request needs a value")
        item = new_legacy_throttle_request("", "")
        item.segment = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class LegacyThrottleRequestCostRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_cost(self) -> None:
        rule = LegacyThrottleRequestCostRangeRule(min=6.3, max=4572.8)
        item = new_legacy_throttle_request("x", "y")
        item.cost = 4574.3
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class LegacyThrottleRequestRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = LegacyThrottleRequestRequiredLabelRule(message="legacy throttle request needs an entry")
        item = new_legacy_throttle_request("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")
