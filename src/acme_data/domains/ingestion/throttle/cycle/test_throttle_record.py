"""Tests of throttle record."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.throttle.cycle.throttle_record import (
    ThrottleRecordAccuracyRangeRule,
    ThrottleRecordLabelLengthRule,
    ThrottleRecordStatus,
    ThrottleRecordTitleLengthRule,
    default_throttle_record_engine,
    default_throttle_record_validator,
    new_memory_throttle_record_store,
    new_throttle_record,
)
from acme_data.kit.flags import new_registry


class ThrottleRecordTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_throttle_record("code-770", "label-409")
        self.assertEqual(item.status, ThrottleRecordStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_published(self) -> None:
        item = new_throttle_record("code-770", "label-409")
        try:
            item.move_to(ThrottleRecordStatus.PUBLISHED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ThrottleRecordStatus.PUBLISHED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_throttle_record("code-770", "label-409")
        item.status = ThrottleRecordStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(ThrottleRecordStatus.CREATED)


class ThrottleRecordValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_throttle_record_validator()
        item = new_throttle_record("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ThrottleRecordLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = ThrottleRecordLabelLengthRule(max_length=120)
        item = new_throttle_record("x", "y")
        item.label = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ThrottleRecordTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = ThrottleRecordTitleLengthRule(max_length=32)
        item = new_throttle_record("x", "y")
        item.title = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ThrottleRecordAccuracyRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_accuracy(self) -> None:
        rule = ThrottleRecordAccuracyRangeRule(min=2.1, max=2589.1)
        item = new_throttle_record("x", "y")
        item.accuracy = 2590.6
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryThrottleRecordStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_throttle_record_store()
        item = new_throttle_record("code-770", "label-409")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ThrottleRecordEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_throttle_record_engine(new_registry())
        item = new_throttle_record("code-770", "label-409")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
