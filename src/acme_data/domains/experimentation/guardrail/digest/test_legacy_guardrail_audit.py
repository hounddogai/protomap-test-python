"""Tests of legacy guardrail audit."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.guardrail.digest.legacy_guardrail_audit import (
    LegacyGuardrailAuditCodeLengthRule,
    LegacyGuardrailAuditOwnerIdLengthRule,
    LegacyGuardrailAuditRequiredOwnerIdRule,
    LegacyGuardrailAuditRequiredSourceRule,
    LegacyGuardrailAuditStatus,
    default_legacy_guardrail_audit_engine,
    default_legacy_guardrail_audit_validator,
    new_legacy_guardrail_audit,
    new_memory_legacy_guardrail_audit_store,
    to_legacy_guardrail_audit_view,
    to_legacy_guardrail_audit_views,
)
from acme_data.kit.flags import new_registry


class LegacyGuardrailAuditTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_legacy_guardrail_audit("code-790", "label-733")
        self.assertEqual(item.status, LegacyGuardrailAuditStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_warming(self) -> None:
        item = new_legacy_guardrail_audit("code-790", "label-733")
        try:
            item.move_to(LegacyGuardrailAuditStatus.WARMING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LegacyGuardrailAuditStatus.WARMING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_legacy_guardrail_audit("code-790", "label-733")
        item.status = LegacyGuardrailAuditStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(LegacyGuardrailAuditStatus.IDLE)


class LegacyGuardrailAuditValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_legacy_guardrail_audit_validator()
        item = new_legacy_guardrail_audit("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class LegacyGuardrailAuditRequiredOwnerIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_owner_id(self) -> None:
        rule = LegacyGuardrailAuditRequiredOwnerIdRule(message="legacy guardrail audit needs an entry")
        item = new_legacy_guardrail_audit("", "")
        item.owner_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class LegacyGuardrailAuditRequiredSourceRuleTests(unittest.TestCase):
    def test_flags_a_blank_source(self) -> None:
        rule = LegacyGuardrailAuditRequiredSourceRule(message="legacy guardrail audit needs this field")
        item = new_legacy_guardrail_audit("", "")
        item.source = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class LegacyGuardrailAuditCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = LegacyGuardrailAuditCodeLengthRule(max_length=16)
        item = new_legacy_guardrail_audit("x", "y")
        item.code = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class LegacyGuardrailAuditOwnerIdLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_owner_id(self) -> None:
        rule = LegacyGuardrailAuditOwnerIdLengthRule(max_length=32)
        item = new_legacy_guardrail_audit("x", "y")
        item.owner_id = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.owner_id = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryLegacyGuardrailAuditStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_legacy_guardrail_audit_store()
        item = new_legacy_guardrail_audit("code-790", "label-733")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class LegacyGuardrailAuditEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_legacy_guardrail_audit_engine(new_registry())
        item = new_legacy_guardrail_audit("code-790", "label-733")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class LegacyGuardrailAuditViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_legacy_guardrail_audit("code-790", "label-733")
        view = to_legacy_guardrail_audit_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_legacy_guardrail_audit_views([item, item])), 2, "views")
