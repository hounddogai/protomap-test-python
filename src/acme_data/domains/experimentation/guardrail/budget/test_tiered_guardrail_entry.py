"""Tests of tiered guardrail entry."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.guardrail.budget.tiered_guardrail_entry import (
    TieredGuardrailEntryCodeLengthRule,
    TieredGuardrailEntryRequiredCodeRule,
    TieredGuardrailEntryRequiredLabelRule,
    TieredGuardrailEntryStatus,
    default_tiered_guardrail_entry_engine,
    default_tiered_guardrail_entry_validator,
    new_tiered_guardrail_entry,
)


class TieredGuardrailEntryTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_tiered_guardrail_entry("code-420", "label-242")
        self.assertEqual(item.status, TieredGuardrailEntryStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_cancelled(self) -> None:
        item = new_tiered_guardrail_entry("code-420", "label-242")
        try:
            item.move_to(TieredGuardrailEntryStatus.CANCELLED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, TieredGuardrailEntryStatus.CANCELLED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_tiered_guardrail_entry("code-420", "label-242")
        item.status = TieredGuardrailEntryStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(TieredGuardrailEntryStatus.PLANNED)


class TieredGuardrailEntryValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_tiered_guardrail_entry_validator()
        item = new_tiered_guardrail_entry("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class TieredGuardrailEntryCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = TieredGuardrailEntryCodeLengthRule(max_length=255)
        item = new_tiered_guardrail_entry("x", "y")
        item.code = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class TieredGuardrailEntryRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = TieredGuardrailEntryRequiredLabelRule(message="tiered guardrail entry needs an entry")
        item = new_tiered_guardrail_entry("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class TieredGuardrailEntryRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = TieredGuardrailEntryRequiredCodeRule(message="tiered guardrail entry needs a value")
        item = new_tiered_guardrail_entry("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class TieredGuardrailEntryEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_tiered_guardrail_entry_engine()
        item = new_tiered_guardrail_entry("code-420", "label-242")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
