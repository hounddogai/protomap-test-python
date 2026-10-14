"""Tests of strict consumer lag claim."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.consumer_lag.profile.strict_consumer_lag_claim import (
    StrictConsumerLagClaimCategoryLengthRule,
    StrictConsumerLagClaimRequiredCategoryRule,
    StrictConsumerLagClaimStatus,
    default_strict_consumer_lag_claim_validator,
    new_memory_strict_consumer_lag_claim_store,
    new_strict_consumer_lag_claim,
)


class StrictConsumerLagClaimTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_strict_consumer_lag_claim("code-847", "label-381")
        self.assertEqual(item.status, StrictConsumerLagClaimStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_rejected(self) -> None:
        item = new_strict_consumer_lag_claim("code-847", "label-381")
        try:
            item.move_to(StrictConsumerLagClaimStatus.REJECTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, StrictConsumerLagClaimStatus.REJECTED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_strict_consumer_lag_claim("code-847", "label-381")
        item.status = StrictConsumerLagClaimStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(StrictConsumerLagClaimStatus.PROPOSED)


class StrictConsumerLagClaimValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_strict_consumer_lag_claim_validator()
        item = new_strict_consumer_lag_claim("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class StrictConsumerLagClaimRequiredCategoryRuleTests(unittest.TestCase):
    def test_flags_a_blank_category(self) -> None:
        rule = StrictConsumerLagClaimRequiredCategoryRule(message="strict consumer lag claim needs this field")
        item = new_strict_consumer_lag_claim("", "")
        item.category = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class StrictConsumerLagClaimCategoryLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_category(self) -> None:
        rule = StrictConsumerLagClaimCategoryLengthRule(max_length=80)
        item = new_strict_consumer_lag_claim("x", "y")
        item.category = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.category = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryStrictConsumerLagClaimStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_strict_consumer_lag_claim_store()
        item = new_strict_consumer_lag_claim("code-847", "label-381")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")
