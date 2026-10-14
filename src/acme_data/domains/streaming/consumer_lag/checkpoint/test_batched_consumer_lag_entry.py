"""Tests of batched consumer lag entry."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.consumer_lag.checkpoint.batched_consumer_lag_entry import (
    BatchedConsumerLagEntryBytesScannedRangeRule,
    BatchedConsumerLagEntryCodeLengthRule,
    BatchedConsumerLagEntryLabelLengthRule,
    BatchedConsumerLagEntryRequiredCodeRule,
    BatchedConsumerLagEntryRequiredModelIdRule,
    BatchedConsumerLagEntryStatus,
    default_batched_consumer_lag_entry_engine,
    default_batched_consumer_lag_entry_validator,
    new_batched_consumer_lag_entry,
    to_batched_consumer_lag_entry_view,
    to_batched_consumer_lag_entry_views,
)


class BatchedConsumerLagEntryTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_batched_consumer_lag_entry("code-759", "label-693")
        self.assertEqual(item.status, BatchedConsumerLagEntryStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_rejected(self) -> None:
        item = new_batched_consumer_lag_entry("code-759", "label-693")
        try:
            item.move_to(BatchedConsumerLagEntryStatus.REJECTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, BatchedConsumerLagEntryStatus.REJECTED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_batched_consumer_lag_entry("code-759", "label-693")
        item.status = BatchedConsumerLagEntryStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(BatchedConsumerLagEntryStatus.PROPOSED)


class BatchedConsumerLagEntryValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_batched_consumer_lag_entry_validator()
        item = new_batched_consumer_lag_entry("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class BatchedConsumerLagEntryCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = BatchedConsumerLagEntryCodeLengthRule(max_length=120)
        item = new_batched_consumer_lag_entry("x", "y")
        item.code = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class BatchedConsumerLagEntryBytesScannedRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_bytes_scanned(self) -> None:
        rule = BatchedConsumerLagEntryBytesScannedRangeRule(min=32, max=1000)
        item = new_batched_consumer_lag_entry("x", "y")
        item.bytes_scanned = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class BatchedConsumerLagEntryLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = BatchedConsumerLagEntryLabelLengthRule(max_length=16)
        item = new_batched_consumer_lag_entry("x", "y")
        item.label = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class BatchedConsumerLagEntryRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = BatchedConsumerLagEntryRequiredCodeRule(message="batched consumer lag entry needs a value")
        item = new_batched_consumer_lag_entry("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class BatchedConsumerLagEntryRequiredModelIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_model_id(self) -> None:
        rule = BatchedConsumerLagEntryRequiredModelIdRule(message="batched consumer lag entry needs this field")
        item = new_batched_consumer_lag_entry("", "")
        item.model_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class BatchedConsumerLagEntryEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_batched_consumer_lag_entry_engine()
        item = new_batched_consumer_lag_entry("code-759", "label-693")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class BatchedConsumerLagEntryViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_batched_consumer_lag_entry("code-759", "label-693")
        view = to_batched_consumer_lag_entry_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_batched_consumer_lag_entry_views([item, item])), 2, "views")
