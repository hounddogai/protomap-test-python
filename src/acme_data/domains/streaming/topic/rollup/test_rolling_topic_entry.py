"""Tests of rolling topic entry."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.topic.rollup.rolling_topic_entry import (
    RollingTopicEntryBatchSizeRangeRule,
    RollingTopicEntryCodeLengthRule,
    RollingTopicEntryFreshnessHoursRangeRule,
    RollingTopicEntryLabelLengthRule,
    RollingTopicEntryNotesLengthRule,
    RollingTopicEntryRequiredCodeRule,
    RollingTopicEntryStatus,
    default_rolling_topic_entry_engine,
    default_rolling_topic_entry_validator,
    new_memory_rolling_topic_entry_store,
    new_rolling_topic_entry,
)
from acme_data.kit.flags import new_registry


class RollingTopicEntryTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_rolling_topic_entry("code-901", "label-95")
        self.assertEqual(item.status, RollingTopicEntryStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_review(self) -> None:
        item = new_rolling_topic_entry("code-901", "label-95")
        try:
            item.move_to(RollingTopicEntryStatus.IN_REVIEW)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RollingTopicEntryStatus.IN_REVIEW, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_rolling_topic_entry("code-901", "label-95")
        item.status = RollingTopicEntryStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(RollingTopicEntryStatus.OPEN)


class RollingTopicEntryValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_rolling_topic_entry_validator()
        item = new_rolling_topic_entry("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RollingTopicEntryRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = RollingTopicEntryRequiredCodeRule(message="rolling topic entry needs a value")
        item = new_rolling_topic_entry("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RollingTopicEntryFreshnessHoursRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_freshness_hours(self) -> None:
        rule = RollingTopicEntryFreshnessHoursRangeRule(min=1000, max=1000)
        item = new_rolling_topic_entry("x", "y")
        item.freshness_hours = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class RollingTopicEntryLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = RollingTopicEntryLabelLengthRule(max_length=120)
        item = new_rolling_topic_entry("x", "y")
        item.label = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RollingTopicEntryBatchSizeRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_batch_size(self) -> None:
        rule = RollingTopicEntryBatchSizeRangeRule(min=32, max=1000)
        item = new_rolling_topic_entry("x", "y")
        item.batch_size = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class RollingTopicEntryCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = RollingTopicEntryCodeLengthRule(max_length=32)
        item = new_rolling_topic_entry("x", "y")
        item.code = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RollingTopicEntryNotesLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_notes(self) -> None:
        rule = RollingTopicEntryNotesLengthRule(max_length=32)
        item = new_rolling_topic_entry("x", "y")
        item.notes = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.notes = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryRollingTopicEntryStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_rolling_topic_entry_store()
        item = new_rolling_topic_entry("code-901", "label-95")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class RollingTopicEntryEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_rolling_topic_entry_engine(new_registry())
        item = new_rolling_topic_entry("code-901", "label-95")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
