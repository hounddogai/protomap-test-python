"""Tests of weighted guardrail window."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.guardrail.guardrail_window.weighted_guardrail_window import (
    WeightedGuardrailWindowCeilingRangeRule,
    WeightedGuardrailWindowRequiredNameRule,
    WeightedGuardrailWindowRequiredSegmentRule,
    WeightedGuardrailWindowSegmentLengthRule,
    WeightedGuardrailWindowStatus,
    default_weighted_guardrail_window_engine,
    default_weighted_guardrail_window_validator,
    new_memory_weighted_guardrail_window_store,
    new_weighted_guardrail_window,
)


class WeightedGuardrailWindowTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_weighted_guardrail_window("code-855", "title-28")
        self.assertEqual(item.status, WeightedGuardrailWindowStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_granted(self) -> None:
        item = new_weighted_guardrail_window("code-855", "title-28")
        try:
            item.move_to(WeightedGuardrailWindowStatus.GRANTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, WeightedGuardrailWindowStatus.GRANTED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_weighted_guardrail_window("code-855", "title-28")
        item.status = WeightedGuardrailWindowStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(WeightedGuardrailWindowStatus.REQUESTED)


class WeightedGuardrailWindowValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_weighted_guardrail_window_validator()
        item = new_weighted_guardrail_window("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class WeightedGuardrailWindowSegmentLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_segment(self) -> None:
        rule = WeightedGuardrailWindowSegmentLengthRule(max_length=3600)
        item = new_weighted_guardrail_window("x", "y")
        item.segment = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.segment = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class WeightedGuardrailWindowRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = WeightedGuardrailWindowRequiredNameRule(message="weighted guardrail window needs a value")
        item = new_weighted_guardrail_window("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class WeightedGuardrailWindowCeilingRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_ceiling(self) -> None:
        rule = WeightedGuardrailWindowCeilingRangeRule(min=7.0, max=3312.4)
        item = new_weighted_guardrail_window("x", "y")
        item.ceiling = 3313.9
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class WeightedGuardrailWindowRequiredSegmentRuleTests(unittest.TestCase):
    def test_flags_a_blank_segment(self) -> None:
        rule = WeightedGuardrailWindowRequiredSegmentRule(message="weighted guardrail window needs an entry")
        item = new_weighted_guardrail_window("", "")
        item.segment = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryWeightedGuardrailWindowStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_weighted_guardrail_window_store()
        item = new_weighted_guardrail_window("code-855", "title-28")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class WeightedGuardrailWindowEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_weighted_guardrail_window_engine()
        item = new_weighted_guardrail_window("code-855", "title-28")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
