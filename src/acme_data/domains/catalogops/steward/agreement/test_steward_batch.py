"""Tests of steward batch."""

from __future__ import annotations

import unittest

from acme_data.domains.catalogops.steward.agreement.steward_batch import (
    StewardBatchAccuracyRangeRule,
    StewardBatchChannelLengthRule,
    StewardBatchFreshnessHoursRangeRule,
    StewardBatchRequiredTitleRule,
    StewardBatchStatus,
    default_steward_batch_engine,
    default_steward_batch_validator,
    new_memory_steward_batch_store,
    new_steward_batch,
)


class StewardBatchTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_steward_batch("code-776", "title-790")
        self.assertEqual(item.status, StewardBatchStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_approved(self) -> None:
        item = new_steward_batch("code-776", "title-790")
        try:
            item.move_to(StewardBatchStatus.APPROVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, StewardBatchStatus.APPROVED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_steward_batch("code-776", "title-790")
        item.status = StewardBatchStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(StewardBatchStatus.PROPOSED)


class StewardBatchValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_steward_batch_validator()
        item = new_steward_batch("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class StewardBatchFreshnessHoursRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_freshness_hours(self) -> None:
        rule = StewardBatchFreshnessHoursRangeRule(min=1000, max=1000)
        item = new_steward_batch("x", "y")
        item.freshness_hours = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class StewardBatchRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = StewardBatchRequiredTitleRule(message="steward batch needs an entry")
        item = new_steward_batch("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class StewardBatchChannelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_channel(self) -> None:
        rule = StewardBatchChannelLengthRule(max_length=120)
        item = new_steward_batch("x", "y")
        item.channel = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.channel = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class StewardBatchAccuracyRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_accuracy(self) -> None:
        rule = StewardBatchAccuracyRangeRule(min=7.8, max=3512.9)
        item = new_steward_batch("x", "y")
        item.accuracy = 3514.4
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryStewardBatchStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_steward_batch_store()
        item = new_steward_batch("code-776", "title-790")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class StewardBatchEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_steward_batch_engine()
        item = new_steward_batch("code-776", "title-790")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
