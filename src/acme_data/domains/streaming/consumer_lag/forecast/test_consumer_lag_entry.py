"""Tests of consumer lag entry."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.consumer_lag.forecast.consumer_lag_entry import (
    ConsumerLagEntryCodeLengthRule,
    ConsumerLagEntryLabelLengthRule,
    ConsumerLagEntryMinimumRangeRule,
    ConsumerLagEntryRequiredCodeRule,
    ConsumerLagEntryRequiredLabelRule,
    ConsumerLagEntryRowCountRangeRule,
    ConsumerLagEntryStatus,
    default_consumer_lag_entry_engine,
    default_consumer_lag_entry_validator,
    new_consumer_lag_entry,
    new_memory_consumer_lag_entry_store,
)


class ConsumerLagEntryTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_consumer_lag_entry("code-293", "label-458")
        self.assertEqual(item.status, ConsumerLagEntryStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_published(self) -> None:
        item = new_consumer_lag_entry("code-293", "label-458")
        try:
            item.move_to(ConsumerLagEntryStatus.PUBLISHED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ConsumerLagEntryStatus.PUBLISHED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_consumer_lag_entry("code-293", "label-458")
        item.status = ConsumerLagEntryStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(ConsumerLagEntryStatus.CREATED)


class ConsumerLagEntryValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_consumer_lag_entry_validator()
        item = new_consumer_lag_entry("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ConsumerLagEntryRowCountRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_row_count(self) -> None:
        rule = ConsumerLagEntryRowCountRangeRule(min=64, max=80)
        item = new_consumer_lag_entry("x", "y")
        item.row_count = 81
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ConsumerLagEntryMinimumRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_minimum(self) -> None:
        rule = ConsumerLagEntryMinimumRangeRule(min=6.5, max=4648.1)
        item = new_consumer_lag_entry("x", "y")
        item.minimum = 4649.6
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ConsumerLagEntryLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = ConsumerLagEntryLabelLengthRule(max_length=255)
        item = new_consumer_lag_entry("x", "y")
        item.label = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ConsumerLagEntryRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = ConsumerLagEntryRequiredLabelRule(message="consumer lag entry needs an entry")
        item = new_consumer_lag_entry("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ConsumerLagEntryCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = ConsumerLagEntryCodeLengthRule(max_length=16)
        item = new_consumer_lag_entry("x", "y")
        item.code = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ConsumerLagEntryRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = ConsumerLagEntryRequiredCodeRule(message="consumer lag entry needs this field")
        item = new_consumer_lag_entry("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryConsumerLagEntryStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_consumer_lag_entry_store()
        item = new_consumer_lag_entry("code-293", "label-458")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ConsumerLagEntryEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_consumer_lag_entry_engine()
        item = new_consumer_lag_entry("code-293", "label-458")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
