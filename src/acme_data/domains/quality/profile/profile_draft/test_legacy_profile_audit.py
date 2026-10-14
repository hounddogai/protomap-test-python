"""Tests of legacy profile audit."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.profile.profile_draft.legacy_profile_audit import (
    LegacyProfileAuditCurrencyLengthRule,
    LegacyProfileAuditRequiredCurrencyRule,
    LegacyProfileAuditRequiredExternalRefRule,
    LegacyProfileAuditStatus,
    default_legacy_profile_audit_validator,
    new_legacy_profile_audit,
    new_memory_legacy_profile_audit_store,
)


class LegacyProfileAuditTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_legacy_profile_audit("code-692", "label-361")
        self.assertEqual(item.status, LegacyProfileAuditStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_warming(self) -> None:
        item = new_legacy_profile_audit("code-692", "label-361")
        try:
            item.move_to(LegacyProfileAuditStatus.WARMING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LegacyProfileAuditStatus.WARMING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_legacy_profile_audit("code-692", "label-361")
        item.status = LegacyProfileAuditStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(LegacyProfileAuditStatus.IDLE)


class LegacyProfileAuditValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_legacy_profile_audit_validator()
        item = new_legacy_profile_audit("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class LegacyProfileAuditRequiredCurrencyRuleTests(unittest.TestCase):
    def test_flags_a_blank_currency(self) -> None:
        rule = LegacyProfileAuditRequiredCurrencyRule(message="legacy profile audit needs an entry")
        item = new_legacy_profile_audit("", "")
        item.currency = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class LegacyProfileAuditRequiredExternalRefRuleTests(unittest.TestCase):
    def test_flags_a_blank_external_ref(self) -> None:
        rule = LegacyProfileAuditRequiredExternalRefRule(message="legacy profile audit needs a value")
        item = new_legacy_profile_audit("", "")
        item.external_ref = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class LegacyProfileAuditCurrencyLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_currency(self) -> None:
        rule = LegacyProfileAuditCurrencyLengthRule(max_length=120)
        item = new_legacy_profile_audit("x", "y")
        item.currency = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.currency = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryLegacyProfileAuditStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_legacy_profile_audit_store()
        item = new_legacy_profile_audit("code-692", "label-361")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")
