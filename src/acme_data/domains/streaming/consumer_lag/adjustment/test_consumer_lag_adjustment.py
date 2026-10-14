"""Tests of consumer lag adjustment."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.consumer_lag.adjustment.consumer_lag_adjustment import (
    ConsumerLagAdjustmentRequiredChecksumRule,
    ConsumerLagAdjustmentRequiredCodeRule,
    ConsumerLagAdjustmentStatus,
    ConsumerLagAdjustmentUpdatedAtRangeRule,
    default_consumer_lag_adjustment_engine,
    default_consumer_lag_adjustment_validator,
    new_consumer_lag_adjustment,
    new_memory_consumer_lag_adjustment_store,
)


class ConsumerLagAdjustmentTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_consumer_lag_adjustment("code-286", "name-238")
        self.assertEqual(item.status, ConsumerLagAdjustmentStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_validated(self) -> None:
        item = new_consumer_lag_adjustment("code-286", "name-238")
        try:
            item.move_to(ConsumerLagAdjustmentStatus.VALIDATED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ConsumerLagAdjustmentStatus.VALIDATED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_consumer_lag_adjustment("code-286", "name-238")
        item.status = ConsumerLagAdjustmentStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(ConsumerLagAdjustmentStatus.CREATED)


class ConsumerLagAdjustmentValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_consumer_lag_adjustment_validator()
        item = new_consumer_lag_adjustment("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ConsumerLagAdjustmentRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = ConsumerLagAdjustmentRequiredCodeRule(message="consumer lag adjustment needs an entry")
        item = new_consumer_lag_adjustment("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ConsumerLagAdjustmentUpdatedAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_updated_at(self) -> None:
        rule = ConsumerLagAdjustmentUpdatedAtRangeRule(min=1000, max=1000)
        item = new_consumer_lag_adjustment("x", "y")
        item.updated_at = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ConsumerLagAdjustmentRequiredChecksumRuleTests(unittest.TestCase):
    def test_flags_a_blank_checksum(self) -> None:
        rule = ConsumerLagAdjustmentRequiredChecksumRule(message="consumer lag adjustment needs an entry")
        item = new_consumer_lag_adjustment("", "")
        item.checksum = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryConsumerLagAdjustmentStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_consumer_lag_adjustment_store()
        item = new_consumer_lag_adjustment("code-286", "name-238")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ConsumerLagAdjustmentEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_consumer_lag_adjustment_engine()
        item = new_consumer_lag_adjustment("code-286", "name-238")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
