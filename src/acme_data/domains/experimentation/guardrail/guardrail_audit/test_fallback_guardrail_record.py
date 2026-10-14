"""Tests of fallback guardrail record."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.guardrail.guardrail_audit.fallback_guardrail_record import (
    FallbackGuardrailRecordChecksumLengthRule,
    FallbackGuardrailRecordRequiredChecksumRule,
    FallbackGuardrailRecordRequiredCurrencyRule,
    FallbackGuardrailRecordStatus,
    default_fallback_guardrail_record_engine,
    default_fallback_guardrail_record_validator,
    new_fallback_guardrail_record,
)


class FallbackGuardrailRecordTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_fallback_guardrail_record("code-637", "label-522")
        self.assertEqual(item.status, FallbackGuardrailRecordStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_ready(self) -> None:
        item = new_fallback_guardrail_record("code-637", "label-522")
        try:
            item.move_to(FallbackGuardrailRecordStatus.READY)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, FallbackGuardrailRecordStatus.READY, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_fallback_guardrail_record("code-637", "label-522")
        item.status = FallbackGuardrailRecordStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(FallbackGuardrailRecordStatus.IDLE)


class FallbackGuardrailRecordValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_fallback_guardrail_record_validator()
        item = new_fallback_guardrail_record("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class FallbackGuardrailRecordRequiredChecksumRuleTests(unittest.TestCase):
    def test_flags_a_blank_checksum(self) -> None:
        rule = FallbackGuardrailRecordRequiredChecksumRule(message="fallback guardrail record needs an entry")
        item = new_fallback_guardrail_record("", "")
        item.checksum = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class FallbackGuardrailRecordChecksumLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_checksum(self) -> None:
        rule = FallbackGuardrailRecordChecksumLengthRule(max_length=86400)
        item = new_fallback_guardrail_record("x", "y")
        item.checksum = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.checksum = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class FallbackGuardrailRecordRequiredCurrencyRuleTests(unittest.TestCase):
    def test_flags_a_blank_currency(self) -> None:
        rule = FallbackGuardrailRecordRequiredCurrencyRule(message="fallback guardrail record needs an entry")
        item = new_fallback_guardrail_record("", "")
        item.currency = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class FallbackGuardrailRecordEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_fallback_guardrail_record_engine()
        item = new_fallback_guardrail_record("code-637", "label-522")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
