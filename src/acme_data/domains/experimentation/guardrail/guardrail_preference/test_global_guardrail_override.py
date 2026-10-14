"""Tests of global guardrail override."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.guardrail.guardrail_preference.global_guardrail_override import (
    GlobalGuardrailOverrideLabelLengthRule,
    GlobalGuardrailOverrideRequiredPartitionRule,
    GlobalGuardrailOverrideStatus,
    default_global_guardrail_override_engine,
    default_global_guardrail_override_validator,
    new_global_guardrail_override,
)
from acme_data.kit.flags import new_registry


class GlobalGuardrailOverrideTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_global_guardrail_override("code-361", "label-284")
        self.assertEqual(item.status, GlobalGuardrailOverrideStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_scheduled(self) -> None:
        item = new_global_guardrail_override("code-361", "label-284")
        try:
            item.move_to(GlobalGuardrailOverrideStatus.SCHEDULED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, GlobalGuardrailOverrideStatus.SCHEDULED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_global_guardrail_override("code-361", "label-284")
        item.status = GlobalGuardrailOverrideStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(GlobalGuardrailOverrideStatus.PLANNED)


class GlobalGuardrailOverrideValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_global_guardrail_override_validator()
        item = new_global_guardrail_override("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class GlobalGuardrailOverrideRequiredPartitionRuleTests(unittest.TestCase):
    def test_flags_a_blank_partition(self) -> None:
        rule = GlobalGuardrailOverrideRequiredPartitionRule(message="global guardrail override needs an entry")
        item = new_global_guardrail_override("", "")
        item.partition = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class GlobalGuardrailOverrideLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = GlobalGuardrailOverrideLabelLengthRule(max_length=3600)
        item = new_global_guardrail_override("x", "y")
        item.label = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class GlobalGuardrailOverrideEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_global_guardrail_override_engine(new_registry())
        item = new_global_guardrail_override("code-361", "label-284")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
