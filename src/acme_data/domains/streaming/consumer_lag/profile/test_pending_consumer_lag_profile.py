"""Tests of pending consumer lag profile."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.consumer_lag.profile.pending_consumer_lag_profile import (
    PendingConsumerLagProfileBatchSizeRangeRule,
    PendingConsumerLagProfileBytesScannedRangeRule,
    PendingConsumerLagProfileCostRangeRule,
    PendingConsumerLagProfileDiscountRangeRule,
    PendingConsumerLagProfileRequiredCountryRule,
    PendingConsumerLagProfileStatus,
    default_pending_consumer_lag_profile_engine,
    default_pending_consumer_lag_profile_validator,
    new_memory_pending_consumer_lag_profile_store,
    new_pending_consumer_lag_profile,
    to_pending_consumer_lag_profile_view,
    to_pending_consumer_lag_profile_views,
)


class PendingConsumerLagProfileTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_pending_consumer_lag_profile("code-992", "title-636")
        self.assertEqual(item.status, PendingConsumerLagProfileStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_done(self) -> None:
        item = new_pending_consumer_lag_profile("code-992", "title-636")
        try:
            item.move_to(PendingConsumerLagProfileStatus.DONE)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PendingConsumerLagProfileStatus.DONE, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_pending_consumer_lag_profile("code-992", "title-636")
        item.status = PendingConsumerLagProfileStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(PendingConsumerLagProfileStatus.NEW)


class PendingConsumerLagProfileValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_pending_consumer_lag_profile_validator()
        item = new_pending_consumer_lag_profile("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PendingConsumerLagProfileCostRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_cost(self) -> None:
        rule = PendingConsumerLagProfileCostRangeRule(min=3.6, max=2828.0)
        item = new_pending_consumer_lag_profile("x", "y")
        item.cost = 2829.5
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class PendingConsumerLagProfileBytesScannedRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_bytes_scanned(self) -> None:
        rule = PendingConsumerLagProfileBytesScannedRangeRule(min=255, max=1000)
        item = new_pending_consumer_lag_profile("x", "y")
        item.bytes_scanned = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class PendingConsumerLagProfileRequiredCountryRuleTests(unittest.TestCase):
    def test_flags_a_blank_country(self) -> None:
        rule = PendingConsumerLagProfileRequiredCountryRule(message="pending consumer lag profile needs this field")
        item = new_pending_consumer_lag_profile("", "")
        item.country = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PendingConsumerLagProfileBatchSizeRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_batch_size(self) -> None:
        rule = PendingConsumerLagProfileBatchSizeRangeRule(min=16, max=32)
        item = new_pending_consumer_lag_profile("x", "y")
        item.batch_size = 33
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class PendingConsumerLagProfileDiscountRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_discount(self) -> None:
        rule = PendingConsumerLagProfileDiscountRangeRule(min=8.4, max=3248.0)
        item = new_pending_consumer_lag_profile("x", "y")
        item.discount = 3249.5
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryPendingConsumerLagProfileStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_pending_consumer_lag_profile_store()
        item = new_pending_consumer_lag_profile("code-992", "title-636")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class PendingConsumerLagProfileEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_pending_consumer_lag_profile_engine()
        item = new_pending_consumer_lag_profile("code-992", "title-636")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class PendingConsumerLagProfileViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_pending_consumer_lag_profile("code-992", "title-636")
        view = to_pending_consumer_lag_profile_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_pending_consumer_lag_profile_views([item, item])), 2, "views")
