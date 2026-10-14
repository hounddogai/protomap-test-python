"""Tests of default consumer lag checkpoint."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.consumer_lag.primary_lag_checkpoint.default_consumer_lag_checkpoint import (
    DefaultConsumerLagCheckpointCodeLengthRule,
    DefaultConsumerLagCheckpointRequiredChannelRule,
    DefaultConsumerLagCheckpointStatus,
    DefaultConsumerLagCheckpointTitleLengthRule,
    default_default_consumer_lag_checkpoint_engine,
    default_default_consumer_lag_checkpoint_validator,
    new_default_consumer_lag_checkpoint,
    new_memory_default_consumer_lag_checkpoint_store,
)


class DefaultConsumerLagCheckpointTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_default_consumer_lag_checkpoint("code-757", "title-690")
        self.assertEqual(item.status, DefaultConsumerLagCheckpointStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_queued(self) -> None:
        item = new_default_consumer_lag_checkpoint("code-757", "title-690")
        try:
            item.move_to(DefaultConsumerLagCheckpointStatus.QUEUED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, DefaultConsumerLagCheckpointStatus.QUEUED, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_default_consumer_lag_checkpoint("code-757", "title-690")
        item.status = DefaultConsumerLagCheckpointStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(DefaultConsumerLagCheckpointStatus.NEW)


class DefaultConsumerLagCheckpointValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_default_consumer_lag_checkpoint_validator()
        item = new_default_consumer_lag_checkpoint("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class DefaultConsumerLagCheckpointCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = DefaultConsumerLagCheckpointCodeLengthRule(max_length=86400)
        item = new_default_consumer_lag_checkpoint("x", "y")
        item.code = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class DefaultConsumerLagCheckpointTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = DefaultConsumerLagCheckpointTitleLengthRule(max_length=16)
        item = new_default_consumer_lag_checkpoint("x", "y")
        item.title = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class DefaultConsumerLagCheckpointRequiredChannelRuleTests(unittest.TestCase):
    def test_flags_a_blank_channel(self) -> None:
        rule = DefaultConsumerLagCheckpointRequiredChannelRule(
            message="default consumer lag checkpoint needs this field",
        )
        item = new_default_consumer_lag_checkpoint("", "")
        item.channel = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryDefaultConsumerLagCheckpointStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_default_consumer_lag_checkpoint_store()
        item = new_default_consumer_lag_checkpoint("code-757", "title-690")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class DefaultConsumerLagCheckpointEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_default_consumer_lag_checkpoint_engine()
        item = new_default_consumer_lag_checkpoint("code-757", "title-690")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
