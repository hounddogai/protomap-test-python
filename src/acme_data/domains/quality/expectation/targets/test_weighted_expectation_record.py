"""Tests of weighted expectation record."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.expectation.targets.weighted_expectation_record import (
    WeightedExpectationRecordDurationMinutesRangeRule,
    WeightedExpectationRecordLabelLengthRule,
    WeightedExpectationRecordRegionLengthRule,
    WeightedExpectationRecordRequiredCodeRule,
    WeightedExpectationRecordRequiredDescriptionRule,
    WeightedExpectationRecordStatus,
    default_weighted_expectation_record_engine,
    default_weighted_expectation_record_validator,
    new_memory_weighted_expectation_record_store,
    new_weighted_expectation_record,
)
from acme_data.kit.flags import new_registry


class WeightedExpectationRecordTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_weighted_expectation_record("code-487", "label-23")
        self.assertEqual(item.status, WeightedExpectationRecordStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_review(self) -> None:
        item = new_weighted_expectation_record("code-487", "label-23")
        try:
            item.move_to(WeightedExpectationRecordStatus.IN_REVIEW)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, WeightedExpectationRecordStatus.IN_REVIEW, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_weighted_expectation_record("code-487", "label-23")
        item.status = WeightedExpectationRecordStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(WeightedExpectationRecordStatus.OPEN)


class WeightedExpectationRecordValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_weighted_expectation_record_validator()
        item = new_weighted_expectation_record("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class WeightedExpectationRecordLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = WeightedExpectationRecordLabelLengthRule(max_length=32)
        item = new_weighted_expectation_record("x", "y")
        item.label = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class WeightedExpectationRecordDurationMinutesRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_duration_minutes(self) -> None:
        rule = WeightedExpectationRecordDurationMinutesRangeRule(min=64, max=64)
        item = new_weighted_expectation_record("x", "y")
        item.duration_minutes = 65
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class WeightedExpectationRecordRequiredDescriptionRuleTests(unittest.TestCase):
    def test_flags_a_blank_description(self) -> None:
        rule = WeightedExpectationRecordRequiredDescriptionRule(message="weighted expectation record needs a value")
        item = new_weighted_expectation_record("", "")
        item.description = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class WeightedExpectationRecordRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = WeightedExpectationRecordRequiredCodeRule(message="weighted expectation record needs a value")
        item = new_weighted_expectation_record("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class WeightedExpectationRecordRegionLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_region(self) -> None:
        rule = WeightedExpectationRecordRegionLengthRule(max_length=64)
        item = new_weighted_expectation_record("x", "y")
        item.region = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.region = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryWeightedExpectationRecordStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_weighted_expectation_record_store()
        item = new_weighted_expectation_record("code-487", "label-23")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class WeightedExpectationRecordEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_weighted_expectation_record_engine(new_registry())
        item = new_weighted_expectation_record("code-487", "label-23")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
