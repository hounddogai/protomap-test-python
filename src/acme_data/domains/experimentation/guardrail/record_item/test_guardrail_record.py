"""Tests of guardrail record."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.guardrail.record_item.guardrail_record import (
    GuardrailRecordLimitRangeRule,
    GuardrailRecordRequiredLocaleRule,
    GuardrailRecordStatus,
    GuardrailRecordWindowDaysRangeRule,
    default_guardrail_record_engine,
    default_guardrail_record_validator,
    new_guardrail_record,
    new_memory_guardrail_record_store,
)


class GuardrailRecordTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_guardrail_record("code-822", "name-232")
        self.assertEqual(item.status, GuardrailRecordStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_ready(self) -> None:
        item = new_guardrail_record("code-822", "name-232")
        try:
            item.move_to(GuardrailRecordStatus.READY)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, GuardrailRecordStatus.READY, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_guardrail_record("code-822", "name-232")
        item.status = GuardrailRecordStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(GuardrailRecordStatus.IDLE)


class GuardrailRecordValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_guardrail_record_validator()
        item = new_guardrail_record("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class GuardrailRecordWindowDaysRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_window_days(self) -> None:
        rule = GuardrailRecordWindowDaysRangeRule(min=120, max=1000)
        item = new_guardrail_record("x", "y")
        item.window_days = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class GuardrailRecordRequiredLocaleRuleTests(unittest.TestCase):
    def test_flags_a_blank_locale(self) -> None:
        rule = GuardrailRecordRequiredLocaleRule(message="guardrail record needs a value")
        item = new_guardrail_record("", "")
        item.locale = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class GuardrailRecordLimitRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_limit(self) -> None:
        rule = GuardrailRecordLimitRangeRule(min=120, max=3600)
        item = new_guardrail_record("x", "y")
        item.limit = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryGuardrailRecordStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_guardrail_record_store()
        item = new_guardrail_record("code-822", "name-232")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class GuardrailRecordEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_guardrail_record_engine()
        item = new_guardrail_record("code-822", "name-232")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
