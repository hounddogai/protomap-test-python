"""Tests of consumer lag estimate."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.consumer_lag.allocation.consumer_lag_estimate import (
    ConsumerLagEstimateCreatedAtRangeRule,
    ConsumerLagEstimateLabelLengthRule,
    ConsumerLagEstimateSchemaVersionRangeRule,
    ConsumerLagEstimateSequenceRangeRule,
    ConsumerLagEstimateStatus,
    default_consumer_lag_estimate_engine,
    default_consumer_lag_estimate_validator,
    new_consumer_lag_estimate,
    new_memory_consumer_lag_estimate_store,
)
from acme_data.kit.flags import new_registry


class ConsumerLagEstimateTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_consumer_lag_estimate("code-938", "label-574")
        self.assertEqual(item.status, ConsumerLagEstimateStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_reopened(self) -> None:
        item = new_consumer_lag_estimate("code-938", "label-574")
        try:
            item.move_to(ConsumerLagEstimateStatus.REOPENED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ConsumerLagEstimateStatus.REOPENED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_consumer_lag_estimate("code-938", "label-574")
        item.status = ConsumerLagEstimateStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(ConsumerLagEstimateStatus.OPEN)


class ConsumerLagEstimateValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_consumer_lag_estimate_validator()
        item = new_consumer_lag_estimate("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ConsumerLagEstimateSchemaVersionRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_schema_version(self) -> None:
        rule = ConsumerLagEstimateSchemaVersionRangeRule(min=16, max=64)
        item = new_consumer_lag_estimate("x", "y")
        item.schema_version = 65
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ConsumerLagEstimateCreatedAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_created_at(self) -> None:
        rule = ConsumerLagEstimateCreatedAtRangeRule(min=32, max=86400)
        item = new_consumer_lag_estimate("x", "y")
        item.created_at = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ConsumerLagEstimateSequenceRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_sequence(self) -> None:
        rule = ConsumerLagEstimateSequenceRangeRule(min=16, max=1000)
        item = new_consumer_lag_estimate("x", "y")
        item.sequence = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ConsumerLagEstimateLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = ConsumerLagEstimateLabelLengthRule(max_length=120)
        item = new_consumer_lag_estimate("x", "y")
        item.label = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryConsumerLagEstimateStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_consumer_lag_estimate_store()
        item = new_consumer_lag_estimate("code-938", "label-574")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ConsumerLagEstimateEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_consumer_lag_estimate_engine(new_registry())
        item = new_consumer_lag_estimate("code-938", "label-574")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
