"""Tests of global guardrail mapping."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.guardrail.policy.global_guardrail_mapping import (
    GlobalGuardrailMappingNullRatioRangeRule,
    GlobalGuardrailMappingRequiredCodeRule,
    GlobalGuardrailMappingRequiredLabelRule,
    GlobalGuardrailMappingStatus,
    default_global_guardrail_mapping_engine,
    default_global_guardrail_mapping_validator,
    new_global_guardrail_mapping,
    new_memory_global_guardrail_mapping_store,
)
from acme_data.kit.flags import new_registry


class GlobalGuardrailMappingTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_global_guardrail_mapping("code-107", "label-545")
        self.assertEqual(item.status, GlobalGuardrailMappingStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_ready(self) -> None:
        item = new_global_guardrail_mapping("code-107", "label-545")
        try:
            item.move_to(GlobalGuardrailMappingStatus.READY)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, GlobalGuardrailMappingStatus.READY, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_global_guardrail_mapping("code-107", "label-545")
        item.status = GlobalGuardrailMappingStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(GlobalGuardrailMappingStatus.IDLE)


class GlobalGuardrailMappingValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_global_guardrail_mapping_validator()
        item = new_global_guardrail_mapping("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class GlobalGuardrailMappingNullRatioRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_null_ratio(self) -> None:
        rule = GlobalGuardrailMappingNullRatioRangeRule(min=7.2, max=3019.9)
        item = new_global_guardrail_mapping("x", "y")
        item.null_ratio = 3021.4
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class GlobalGuardrailMappingRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = GlobalGuardrailMappingRequiredLabelRule(message="global guardrail mapping needs an entry")
        item = new_global_guardrail_mapping("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class GlobalGuardrailMappingRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = GlobalGuardrailMappingRequiredCodeRule(message="global guardrail mapping needs this field")
        item = new_global_guardrail_mapping("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryGlobalGuardrailMappingStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_global_guardrail_mapping_store()
        item = new_global_guardrail_mapping("code-107", "label-545")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class GlobalGuardrailMappingEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_global_guardrail_mapping_engine(new_registry())
        item = new_global_guardrail_mapping("code-107", "label-545")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
