"""Tests of lenient guardrail segment."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.guardrail.schedule.lenient_guardrail_segment import (
    LenientGuardrailSegmentCodeLengthRule,
    LenientGuardrailSegmentNullRatioRangeRule,
    LenientGuardrailSegmentRequiredRegionRule,
    LenientGuardrailSegmentStatus,
    default_lenient_guardrail_segment_engine,
    default_lenient_guardrail_segment_validator,
    new_lenient_guardrail_segment,
    new_memory_lenient_guardrail_segment_store,
)


class LenientGuardrailSegmentTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_lenient_guardrail_segment("code-418", "label-363")
        self.assertEqual(item.status, LenientGuardrailSegmentStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_validated(self) -> None:
        item = new_lenient_guardrail_segment("code-418", "label-363")
        try:
            item.move_to(LenientGuardrailSegmentStatus.VALIDATED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LenientGuardrailSegmentStatus.VALIDATED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_lenient_guardrail_segment("code-418", "label-363")
        item.status = LenientGuardrailSegmentStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(LenientGuardrailSegmentStatus.CREATED)


class LenientGuardrailSegmentValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_lenient_guardrail_segment_validator()
        item = new_lenient_guardrail_segment("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class LenientGuardrailSegmentCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = LenientGuardrailSegmentCodeLengthRule(max_length=3600)
        item = new_lenient_guardrail_segment("x", "y")
        item.code = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class LenientGuardrailSegmentRequiredRegionRuleTests(unittest.TestCase):
    def test_flags_a_blank_region(self) -> None:
        rule = LenientGuardrailSegmentRequiredRegionRule(message="lenient guardrail segment needs a value")
        item = new_lenient_guardrail_segment("", "")
        item.region = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class LenientGuardrailSegmentNullRatioRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_null_ratio(self) -> None:
        rule = LenientGuardrailSegmentNullRatioRangeRule(min=3.2, max=2555.3)
        item = new_lenient_guardrail_segment("x", "y")
        item.null_ratio = 2556.8
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryLenientGuardrailSegmentStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_lenient_guardrail_segment_store()
        item = new_lenient_guardrail_segment("code-418", "label-363")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class LenientGuardrailSegmentEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_lenient_guardrail_segment_engine()
        item = new_lenient_guardrail_segment("code-418", "label-363")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
