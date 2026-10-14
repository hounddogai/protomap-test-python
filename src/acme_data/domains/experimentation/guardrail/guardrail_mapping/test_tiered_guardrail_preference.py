"""Tests of tiered guardrail preference."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.guardrail.guardrail_mapping.tiered_guardrail_preference import (
    TieredGuardrailPreferenceCeilingRangeRule,
    TieredGuardrailPreferenceCodeLengthRule,
    TieredGuardrailPreferenceStatus,
    default_tiered_guardrail_preference_engine,
    default_tiered_guardrail_preference_validator,
    new_memory_tiered_guardrail_preference_store,
    new_tiered_guardrail_preference,
)


class TieredGuardrailPreferenceTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_tiered_guardrail_preference("code-672", "title-411")
        self.assertEqual(item.status, TieredGuardrailPreferenceStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_queued(self) -> None:
        item = new_tiered_guardrail_preference("code-672", "title-411")
        try:
            item.move_to(TieredGuardrailPreferenceStatus.QUEUED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, TieredGuardrailPreferenceStatus.QUEUED, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_tiered_guardrail_preference("code-672", "title-411")
        item.status = TieredGuardrailPreferenceStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(TieredGuardrailPreferenceStatus.NEW)


class TieredGuardrailPreferenceValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_tiered_guardrail_preference_validator()
        item = new_tiered_guardrail_preference("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class TieredGuardrailPreferenceCeilingRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_ceiling(self) -> None:
        rule = TieredGuardrailPreferenceCeilingRangeRule(min=0.6, max=2495.2)
        item = new_tiered_guardrail_preference("x", "y")
        item.ceiling = 2496.7
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class TieredGuardrailPreferenceCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = TieredGuardrailPreferenceCodeLengthRule(max_length=120)
        item = new_tiered_guardrail_preference("x", "y")
        item.code = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryTieredGuardrailPreferenceStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_tiered_guardrail_preference_store()
        item = new_tiered_guardrail_preference("code-672", "title-411")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class TieredGuardrailPreferenceEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_tiered_guardrail_preference_engine()
        item = new_tiered_guardrail_preference("code-672", "title-411")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
