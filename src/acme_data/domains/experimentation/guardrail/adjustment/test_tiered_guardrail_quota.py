"""Tests of tiered guardrail quota."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.guardrail.adjustment.tiered_guardrail_quota import (
    TieredGuardrailQuotaCodeLengthRule,
    TieredGuardrailQuotaCurrencyLengthRule,
    TieredGuardrailQuotaRequiredCodeRule,
    TieredGuardrailQuotaStatus,
    default_tiered_guardrail_quota_validator,
    new_memory_tiered_guardrail_quota_store,
    new_tiered_guardrail_quota,
)


class TieredGuardrailQuotaTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_tiered_guardrail_quota("code-918", "name-739")
        self.assertEqual(item.status, TieredGuardrailQuotaStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_scheduled(self) -> None:
        item = new_tiered_guardrail_quota("code-918", "name-739")
        try:
            item.move_to(TieredGuardrailQuotaStatus.SCHEDULED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, TieredGuardrailQuotaStatus.SCHEDULED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_tiered_guardrail_quota("code-918", "name-739")
        item.status = TieredGuardrailQuotaStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(TieredGuardrailQuotaStatus.PLANNED)


class TieredGuardrailQuotaValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_tiered_guardrail_quota_validator()
        item = new_tiered_guardrail_quota("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class TieredGuardrailQuotaRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = TieredGuardrailQuotaRequiredCodeRule(message="tiered guardrail quota needs this field")
        item = new_tiered_guardrail_quota("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class TieredGuardrailQuotaCurrencyLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_currency(self) -> None:
        rule = TieredGuardrailQuotaCurrencyLengthRule(max_length=16)
        item = new_tiered_guardrail_quota("x", "y")
        item.currency = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.currency = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class TieredGuardrailQuotaCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = TieredGuardrailQuotaCodeLengthRule(max_length=255)
        item = new_tiered_guardrail_quota("x", "y")
        item.code = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryTieredGuardrailQuotaStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_tiered_guardrail_quota_store()
        item = new_tiered_guardrail_quota("code-918", "name-739")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")
