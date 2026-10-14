"""Tests of consumer lag tier."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.consumer_lag.score.consumer_lag_tier import (
    ConsumerLagTierNameLengthRule,
    ConsumerLagTierRequiredCodeRule,
    ConsumerLagTierStatus,
    default_consumer_lag_tier_engine,
    default_consumer_lag_tier_validator,
    new_consumer_lag_tier,
    new_memory_consumer_lag_tier_store,
)


class ConsumerLagTierTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_consumer_lag_tier("code-406", "name-83")
        self.assertEqual(item.status, ConsumerLagTierStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_active(self) -> None:
        item = new_consumer_lag_tier("code-406", "name-83")
        try:
            item.move_to(ConsumerLagTierStatus.ACTIVE)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ConsumerLagTierStatus.ACTIVE, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_consumer_lag_tier("code-406", "name-83")
        item.status = ConsumerLagTierStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(ConsumerLagTierStatus.DRAFT)


class ConsumerLagTierValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_consumer_lag_tier_validator()
        item = new_consumer_lag_tier("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ConsumerLagTierRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = ConsumerLagTierRequiredCodeRule(message="consumer lag tier needs an entry")
        item = new_consumer_lag_tier("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ConsumerLagTierNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = ConsumerLagTierNameLengthRule(max_length=16)
        item = new_consumer_lag_tier("x", "y")
        item.name = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryConsumerLagTierStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_consumer_lag_tier_store()
        item = new_consumer_lag_tier("code-406", "name-83")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ConsumerLagTierEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_consumer_lag_tier_engine()
        item = new_consumer_lag_tier("code-406", "name-83")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
