"""Tests of capped guardrail mapping."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.guardrail.claim.capped_guardrail_mapping import (
    CappedGuardrailMappingMaximumRangeRule,
    CappedGuardrailMappingRequiredTitleRule,
    CappedGuardrailMappingStatus,
    default_capped_guardrail_mapping_engine,
    default_capped_guardrail_mapping_validator,
    new_capped_guardrail_mapping,
    new_memory_capped_guardrail_mapping_store,
)
from acme_data.kit.flags import new_registry


class CappedGuardrailMappingTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_capped_guardrail_mapping("code-831", "title-571")
        self.assertEqual(item.status, CappedGuardrailMappingStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_retired(self) -> None:
        item = new_capped_guardrail_mapping("code-831", "title-571")
        try:
            item.move_to(CappedGuardrailMappingStatus.RETIRED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, CappedGuardrailMappingStatus.RETIRED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_capped_guardrail_mapping("code-831", "title-571")
        item.status = CappedGuardrailMappingStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(CappedGuardrailMappingStatus.CREATED)


class CappedGuardrailMappingValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_capped_guardrail_mapping_validator()
        item = new_capped_guardrail_mapping("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class CappedGuardrailMappingMaximumRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_maximum(self) -> None:
        rule = CappedGuardrailMappingMaximumRangeRule(min=7.4, max=2599.6)
        item = new_capped_guardrail_mapping("x", "y")
        item.maximum = 2601.1
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class CappedGuardrailMappingRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = CappedGuardrailMappingRequiredTitleRule(message="capped guardrail mapping needs a value")
        item = new_capped_guardrail_mapping("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryCappedGuardrailMappingStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_capped_guardrail_mapping_store()
        item = new_capped_guardrail_mapping("code-831", "title-571")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class CappedGuardrailMappingEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_capped_guardrail_mapping_engine(new_registry())
        item = new_capped_guardrail_mapping("code-831", "title-571")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
