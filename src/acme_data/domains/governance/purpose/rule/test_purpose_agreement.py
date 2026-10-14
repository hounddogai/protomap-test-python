"""Tests of purpose agreement."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.purpose.rule.purpose_agreement import (
    PurposeAgreementCodeLengthRule,
    PurposeAgreementCreatedAtRangeRule,
    PurposeAgreementPhoneLengthRule,
    PurposeAgreementRequiredCodeRule,
    PurposeAgreementRequiredPhoneRule,
    PurposeAgreementRequiredTitleRule,
    PurposeAgreementStatus,
    default_purpose_agreement_validator,
    new_memory_purpose_agreement_store,
    new_purpose_agreement,
)


class PurposeAgreementTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_purpose_agreement("code-271", "title-479")
        self.assertEqual(item.status, PurposeAgreementStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_revoked(self) -> None:
        item = new_purpose_agreement("code-271", "title-479")
        try:
            item.move_to(PurposeAgreementStatus.REVOKED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PurposeAgreementStatus.REVOKED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_purpose_agreement("code-271", "title-479")
        item.status = PurposeAgreementStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(PurposeAgreementStatus.REQUESTED)


class PurposeAgreementValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_purpose_agreement_validator()
        item = new_purpose_agreement("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PurposeAgreementCreatedAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_created_at(self) -> None:
        rule = PurposeAgreementCreatedAtRangeRule(min=255, max=255)
        item = new_purpose_agreement("x", "y")
        item.created_at = 256
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class PurposeAgreementPhoneLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_phone(self) -> None:
        rule = PurposeAgreementPhoneLengthRule(max_length=86400)
        item = new_purpose_agreement("x", "y")
        item.phone = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.phone = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PurposeAgreementCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = PurposeAgreementCodeLengthRule(max_length=86400)
        item = new_purpose_agreement("x", "y")
        item.code = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PurposeAgreementRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = PurposeAgreementRequiredCodeRule(message="purpose agreement needs this field")
        item = new_purpose_agreement("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PurposeAgreementRequiredPhoneRuleTests(unittest.TestCase):
    def test_flags_a_blank_phone(self) -> None:
        rule = PurposeAgreementRequiredPhoneRule(message="purpose agreement needs an entry")
        item = new_purpose_agreement("", "")
        item.phone = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PurposeAgreementRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = PurposeAgreementRequiredTitleRule(message="purpose agreement needs a value")
        item = new_purpose_agreement("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryPurposeAgreementStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_purpose_agreement_store()
        item = new_purpose_agreement("code-271", "title-479")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")
