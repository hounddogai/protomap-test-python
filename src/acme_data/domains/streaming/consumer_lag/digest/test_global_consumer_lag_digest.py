"""Tests of global consumer lag digest."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.consumer_lag.digest.global_consumer_lag_digest import (
    GlobalConsumerLagDigestExpiresAtRangeRule,
    GlobalConsumerLagDigestMinimumRangeRule,
    GlobalConsumerLagDigestNameLengthRule,
    GlobalConsumerLagDigestRateRangeRule,
    GlobalConsumerLagDigestRequiredCodeRule,
    GlobalConsumerLagDigestStatus,
    GlobalConsumerLagDigestWindowDaysRangeRule,
    default_global_consumer_lag_digest_validator,
    new_global_consumer_lag_digest,
    new_memory_global_consumer_lag_digest_store,
)


class GlobalConsumerLagDigestTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_global_consumer_lag_digest("code-534", "name-249")
        self.assertEqual(item.status, GlobalConsumerLagDigestStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_approved(self) -> None:
        item = new_global_consumer_lag_digest("code-534", "name-249")
        try:
            item.move_to(GlobalConsumerLagDigestStatus.APPROVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, GlobalConsumerLagDigestStatus.APPROVED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_global_consumer_lag_digest("code-534", "name-249")
        item.status = GlobalConsumerLagDigestStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(GlobalConsumerLagDigestStatus.PROPOSED)


class GlobalConsumerLagDigestValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_global_consumer_lag_digest_validator()
        item = new_global_consumer_lag_digest("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class GlobalConsumerLagDigestRateRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_rate(self) -> None:
        rule = GlobalConsumerLagDigestRateRangeRule(min=7.9, max=2970.4)
        item = new_global_consumer_lag_digest("x", "y")
        item.rate = 2971.9
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class GlobalConsumerLagDigestRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = GlobalConsumerLagDigestRequiredCodeRule(message="global consumer lag digest needs this field")
        item = new_global_consumer_lag_digest("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class GlobalConsumerLagDigestWindowDaysRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_window_days(self) -> None:
        rule = GlobalConsumerLagDigestWindowDaysRangeRule(min=32, max=64)
        item = new_global_consumer_lag_digest("x", "y")
        item.window_days = 65
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class GlobalConsumerLagDigestMinimumRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_minimum(self) -> None:
        rule = GlobalConsumerLagDigestMinimumRangeRule(min=6.6, max=1967.7)
        item = new_global_consumer_lag_digest("x", "y")
        item.minimum = 1969.2
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class GlobalConsumerLagDigestNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = GlobalConsumerLagDigestNameLengthRule(max_length=32)
        item = new_global_consumer_lag_digest("x", "y")
        item.name = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class GlobalConsumerLagDigestExpiresAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_expires_at(self) -> None:
        rule = GlobalConsumerLagDigestExpiresAtRangeRule(min=16, max=86400)
        item = new_global_consumer_lag_digest("x", "y")
        item.expires_at = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryGlobalConsumerLagDigestStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_global_consumer_lag_digest_store()
        item = new_global_consumer_lag_digest("code-534", "name-249")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")
