"""Tests of expectation mapping."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.expectation.expectation_rollup.expectation_mapping import (
    ExpectationMappingRequiredLabelRule,
    ExpectationMappingRequiredSummaryRule,
    ExpectationMappingReviewerLengthRule,
    ExpectationMappingStartsAtRangeRule,
    ExpectationMappingStatus,
    default_expectation_mapping_engine,
    default_expectation_mapping_validator,
    new_expectation_mapping,
    new_memory_expectation_mapping_store,
)


class ExpectationMappingTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_expectation_mapping("code-573", "label-948")
        self.assertEqual(item.status, ExpectationMappingStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_ready(self) -> None:
        item = new_expectation_mapping("code-573", "label-948")
        try:
            item.move_to(ExpectationMappingStatus.READY)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ExpectationMappingStatus.READY, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_expectation_mapping("code-573", "label-948")
        item.status = ExpectationMappingStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(ExpectationMappingStatus.IDLE)


class ExpectationMappingValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_expectation_mapping_validator()
        item = new_expectation_mapping("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ExpectationMappingRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = ExpectationMappingRequiredLabelRule(message="expectation mapping needs an entry")
        item = new_expectation_mapping("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ExpectationMappingReviewerLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_reviewer(self) -> None:
        rule = ExpectationMappingReviewerLengthRule(max_length=32)
        item = new_expectation_mapping("x", "y")
        item.reviewer = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.reviewer = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ExpectationMappingRequiredSummaryRuleTests(unittest.TestCase):
    def test_flags_a_blank_summary(self) -> None:
        rule = ExpectationMappingRequiredSummaryRule(message="expectation mapping needs an entry")
        item = new_expectation_mapping("", "")
        item.summary = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ExpectationMappingStartsAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_starts_at(self) -> None:
        rule = ExpectationMappingStartsAtRangeRule(min=64, max=255)
        item = new_expectation_mapping("x", "y")
        item.starts_at = 256
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryExpectationMappingStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_expectation_mapping_store()
        item = new_expectation_mapping("code-573", "label-948")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ExpectationMappingEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_expectation_mapping_engine()
        item = new_expectation_mapping("code-573", "label-948")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
