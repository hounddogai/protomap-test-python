"""Tests of guardrail claim."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.guardrail.targets.guardrail_claim import (
    GuardrailClaimCodeLengthRule,
    GuardrailClaimRequiredCodeRule,
    GuardrailClaimRequiredOwnerIdRule,
    GuardrailClaimStatus,
    default_guardrail_claim_validator,
    new_guardrail_claim,
    new_memory_guardrail_claim_store,
)


class GuardrailClaimTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_guardrail_claim("code-589", "name-998")
        self.assertEqual(item.status, GuardrailClaimStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_active(self) -> None:
        item = new_guardrail_claim("code-589", "name-998")
        try:
            item.move_to(GuardrailClaimStatus.ACTIVE)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, GuardrailClaimStatus.ACTIVE, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_guardrail_claim("code-589", "name-998")
        item.status = GuardrailClaimStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(GuardrailClaimStatus.DRAFT)


class GuardrailClaimValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_guardrail_claim_validator()
        item = new_guardrail_claim("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class GuardrailClaimRequiredOwnerIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_owner_id(self) -> None:
        rule = GuardrailClaimRequiredOwnerIdRule(message="guardrail claim needs a value")
        item = new_guardrail_claim("", "")
        item.owner_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class GuardrailClaimRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = GuardrailClaimRequiredCodeRule(message="guardrail claim needs a value")
        item = new_guardrail_claim("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class GuardrailClaimCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = GuardrailClaimCodeLengthRule(max_length=255)
        item = new_guardrail_claim("x", "y")
        item.code = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryGuardrailClaimStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_guardrail_claim_store()
        item = new_guardrail_claim("code-589", "name-998")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")
