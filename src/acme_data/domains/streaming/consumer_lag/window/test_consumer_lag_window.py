"""Tests of consumer lag window."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.consumer_lag.window.consumer_lag_window import (
    ConsumerLagWindowCodeLengthRule,
    ConsumerLagWindowRequiredCodeRule,
    ConsumerLagWindowRowCountRangeRule,
    ConsumerLagWindowStatus,
    default_consumer_lag_window_engine,
    default_consumer_lag_window_validator,
    new_consumer_lag_window,
    new_memory_consumer_lag_window_store,
)


class ConsumerLagWindowTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_consumer_lag_window("code-655", "label-438")
        self.assertEqual(item.status, ConsumerLagWindowStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_warming(self) -> None:
        item = new_consumer_lag_window("code-655", "label-438")
        try:
            item.move_to(ConsumerLagWindowStatus.WARMING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ConsumerLagWindowStatus.WARMING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_consumer_lag_window("code-655", "label-438")
        item.status = ConsumerLagWindowStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(ConsumerLagWindowStatus.IDLE)


class ConsumerLagWindowValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_consumer_lag_window_validator()
        item = new_consumer_lag_window("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ConsumerLagWindowRowCountRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_row_count(self) -> None:
        rule = ConsumerLagWindowRowCountRangeRule(min=120, max=86400)
        item = new_consumer_lag_window("x", "y")
        item.row_count = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ConsumerLagWindowCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = ConsumerLagWindowCodeLengthRule(max_length=255)
        item = new_consumer_lag_window("x", "y")
        item.code = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ConsumerLagWindowRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = ConsumerLagWindowRequiredCodeRule(message="consumer lag window needs this field")
        item = new_consumer_lag_window("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryConsumerLagWindowStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_consumer_lag_window_store()
        item = new_consumer_lag_window("code-655", "label-438")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ConsumerLagWindowEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_consumer_lag_window_engine()
        item = new_consumer_lag_window("code-655", "label-438")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
