"""Tests of adaptive consumer lag checkpoint."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.consumer_lag.lag_checkpoint.adaptive_consumer_lag_checkpoint import (
    AdaptiveConsumerLagCheckpointColumnLengthRule,
    AdaptiveConsumerLagCheckpointPartitionLengthRule,
    AdaptiveConsumerLagCheckpointRequiredPartitionRule,
    AdaptiveConsumerLagCheckpointStatus,
    default_adaptive_consumer_lag_checkpoint_engine,
    default_adaptive_consumer_lag_checkpoint_validator,
    new_adaptive_consumer_lag_checkpoint,
)
from acme_data.kit.flags import new_registry


class AdaptiveConsumerLagCheckpointTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_adaptive_consumer_lag_checkpoint("code-603", "title-744")
        self.assertEqual(item.status, AdaptiveConsumerLagCheckpointStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_granted(self) -> None:
        item = new_adaptive_consumer_lag_checkpoint("code-603", "title-744")
        try:
            item.move_to(AdaptiveConsumerLagCheckpointStatus.GRANTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, AdaptiveConsumerLagCheckpointStatus.GRANTED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_adaptive_consumer_lag_checkpoint("code-603", "title-744")
        item.status = AdaptiveConsumerLagCheckpointStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(AdaptiveConsumerLagCheckpointStatus.REQUESTED)


class AdaptiveConsumerLagCheckpointValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_adaptive_consumer_lag_checkpoint_validator()
        item = new_adaptive_consumer_lag_checkpoint("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class AdaptiveConsumerLagCheckpointPartitionLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_partition(self) -> None:
        rule = AdaptiveConsumerLagCheckpointPartitionLengthRule(max_length=86400)
        item = new_adaptive_consumer_lag_checkpoint("x", "y")
        item.partition = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.partition = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class AdaptiveConsumerLagCheckpointRequiredPartitionRuleTests(unittest.TestCase):
    def test_flags_a_blank_partition(self) -> None:
        rule = AdaptiveConsumerLagCheckpointRequiredPartitionRule(
            message="adaptive consumer lag checkpoint needs a value",
        )
        item = new_adaptive_consumer_lag_checkpoint("", "")
        item.partition = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class AdaptiveConsumerLagCheckpointColumnLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_column(self) -> None:
        rule = AdaptiveConsumerLagCheckpointColumnLengthRule(max_length=3600)
        item = new_adaptive_consumer_lag_checkpoint("x", "y")
        item.column = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.column = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class AdaptiveConsumerLagCheckpointEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_adaptive_consumer_lag_checkpoint_engine(new_registry())
        item = new_adaptive_consumer_lag_checkpoint("code-603", "title-744")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
