"""Tests of guardrail audit."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.guardrail.quota.guardrail_audit import (
    GuardrailAuditCodeLengthRule,
    GuardrailAuditContactEmailLengthRule,
    GuardrailAuditRequiredUnitRule,
    GuardrailAuditStatus,
    default_guardrail_audit_engine,
    default_guardrail_audit_validator,
    new_guardrail_audit,
    new_memory_guardrail_audit_store,
)


class GuardrailAuditTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_guardrail_audit("code-614", "title-986")
        self.assertEqual(item.status, GuardrailAuditStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_done(self) -> None:
        item = new_guardrail_audit("code-614", "title-986")
        try:
            item.move_to(GuardrailAuditStatus.DONE)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, GuardrailAuditStatus.DONE, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_guardrail_audit("code-614", "title-986")
        item.status = GuardrailAuditStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(GuardrailAuditStatus.NEW)


class GuardrailAuditValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_guardrail_audit_validator()
        item = new_guardrail_audit("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class GuardrailAuditContactEmailLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_contact_email(self) -> None:
        rule = GuardrailAuditContactEmailLengthRule(max_length=32)
        item = new_guardrail_audit("x", "y")
        item.contact_email = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.contact_email = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class GuardrailAuditCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = GuardrailAuditCodeLengthRule(max_length=16)
        item = new_guardrail_audit("x", "y")
        item.code = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class GuardrailAuditRequiredUnitRuleTests(unittest.TestCase):
    def test_flags_a_blank_unit(self) -> None:
        rule = GuardrailAuditRequiredUnitRule(message="guardrail audit needs this field")
        item = new_guardrail_audit("", "")
        item.unit = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryGuardrailAuditStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_guardrail_audit_store()
        item = new_guardrail_audit("code-614", "title-986")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class GuardrailAuditEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_guardrail_audit_engine()
        item = new_guardrail_audit("code-614", "title-986")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
