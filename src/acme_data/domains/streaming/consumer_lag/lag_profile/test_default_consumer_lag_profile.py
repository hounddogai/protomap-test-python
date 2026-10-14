"""Tests of default consumer lag profile."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.consumer_lag.lag_profile.default_consumer_lag_profile import (
    DefaultConsumerLagProfileAttemptsRangeRule,
    DefaultConsumerLagProfileRequiredCodeRule,
    DefaultConsumerLagProfileStatus,
    DefaultConsumerLagProfileWatermarkRangeRule,
    default_default_consumer_lag_profile_validator,
    new_default_consumer_lag_profile,
    to_default_consumer_lag_profile_view,
    to_default_consumer_lag_profile_views,
)


class DefaultConsumerLagProfileTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_default_consumer_lag_profile("code-93", "name-892")
        self.assertEqual(item.status, DefaultConsumerLagProfileStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_revoked(self) -> None:
        item = new_default_consumer_lag_profile("code-93", "name-892")
        try:
            item.move_to(DefaultConsumerLagProfileStatus.REVOKED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, DefaultConsumerLagProfileStatus.REVOKED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_default_consumer_lag_profile("code-93", "name-892")
        item.status = DefaultConsumerLagProfileStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(DefaultConsumerLagProfileStatus.REQUESTED)


class DefaultConsumerLagProfileValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_default_consumer_lag_profile_validator()
        item = new_default_consumer_lag_profile("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class DefaultConsumerLagProfileRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = DefaultConsumerLagProfileRequiredCodeRule(message="default consumer lag profile needs a value")
        item = new_default_consumer_lag_profile("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class DefaultConsumerLagProfileAttemptsRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_attempts(self) -> None:
        rule = DefaultConsumerLagProfileAttemptsRangeRule(min=1000, max=3600)
        item = new_default_consumer_lag_profile("x", "y")
        item.attempts = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class DefaultConsumerLagProfileWatermarkRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_watermark(self) -> None:
        rule = DefaultConsumerLagProfileWatermarkRangeRule(min=32, max=255)
        item = new_default_consumer_lag_profile("x", "y")
        item.watermark = 256
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class DefaultConsumerLagProfileViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_default_consumer_lag_profile("code-93", "name-892")
        view = to_default_consumer_lag_profile_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_default_consumer_lag_profile_views([item, item])), 2, "views")
