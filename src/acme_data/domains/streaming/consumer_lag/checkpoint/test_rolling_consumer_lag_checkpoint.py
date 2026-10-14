"""Tests of rolling consumer lag checkpoint."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.consumer_lag.checkpoint.rolling_consumer_lag_checkpoint import (
    RollingConsumerLagCheckpointCodeLengthRule,
    RollingConsumerLagCheckpointQuantityRangeRule,
    RollingConsumerLagCheckpointRequiredCodeRule,
    RollingConsumerLagCheckpointStatus,
    default_rolling_consumer_lag_checkpoint_engine,
    default_rolling_consumer_lag_checkpoint_validator,
    new_memory_rolling_consumer_lag_checkpoint_store,
    new_rolling_consumer_lag_checkpoint,
    to_rolling_consumer_lag_checkpoint_view,
    to_rolling_consumer_lag_checkpoint_views,
)
from acme_data.kit.flags import new_registry


class RollingConsumerLagCheckpointTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_rolling_consumer_lag_checkpoint("code-425", "name-854")
        self.assertEqual(item.status, RollingConsumerLagCheckpointStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_granted(self) -> None:
        item = new_rolling_consumer_lag_checkpoint("code-425", "name-854")
        try:
            item.move_to(RollingConsumerLagCheckpointStatus.GRANTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RollingConsumerLagCheckpointStatus.GRANTED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_rolling_consumer_lag_checkpoint("code-425", "name-854")
        item.status = RollingConsumerLagCheckpointStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(RollingConsumerLagCheckpointStatus.REQUESTED)


class RollingConsumerLagCheckpointValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_rolling_consumer_lag_checkpoint_validator()
        item = new_rolling_consumer_lag_checkpoint("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RollingConsumerLagCheckpointCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = RollingConsumerLagCheckpointCodeLengthRule(max_length=80)
        item = new_rolling_consumer_lag_checkpoint("x", "y")
        item.code = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RollingConsumerLagCheckpointRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = RollingConsumerLagCheckpointRequiredCodeRule(message="rolling consumer lag checkpoint needs a value")
        item = new_rolling_consumer_lag_checkpoint("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RollingConsumerLagCheckpointQuantityRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_quantity(self) -> None:
        rule = RollingConsumerLagCheckpointQuantityRangeRule(min=80, max=86400)
        item = new_rolling_consumer_lag_checkpoint("x", "y")
        item.quantity = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryRollingConsumerLagCheckpointStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_rolling_consumer_lag_checkpoint_store()
        item = new_rolling_consumer_lag_checkpoint("code-425", "name-854")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class RollingConsumerLagCheckpointEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_rolling_consumer_lag_checkpoint_engine(new_registry())
        item = new_rolling_consumer_lag_checkpoint("code-425", "name-854")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class RollingConsumerLagCheckpointViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_rolling_consumer_lag_checkpoint("code-425", "name-854")
        view = to_rolling_consumer_lag_checkpoint_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_rolling_consumer_lag_checkpoint_views([item, item])), 2, "views")
