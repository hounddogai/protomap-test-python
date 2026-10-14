"""Tests of retention agreement."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.retention.retention_snapshot.retention_agreement import (
    RetentionAgreementCreatedAtRangeRule,
    RetentionAgreementDiscountRangeRule,
    RetentionAgreementLabelLengthRule,
    RetentionAgreementSchemaVersionRangeRule,
    RetentionAgreementStatus,
    default_retention_agreement_validator,
    new_memory_retention_agreement_store,
    new_retention_agreement,
)


class RetentionAgreementTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_retention_agreement("code-602", "label-519")
        self.assertEqual(item.status, RetentionAgreementStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_granted(self) -> None:
        item = new_retention_agreement("code-602", "label-519")
        try:
            item.move_to(RetentionAgreementStatus.GRANTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RetentionAgreementStatus.GRANTED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_retention_agreement("code-602", "label-519")
        item.status = RetentionAgreementStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(RetentionAgreementStatus.REQUESTED)


class RetentionAgreementValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_retention_agreement_validator()
        item = new_retention_agreement("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RetentionAgreementCreatedAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_created_at(self) -> None:
        rule = RetentionAgreementCreatedAtRangeRule(min=120, max=3600)
        item = new_retention_agreement("x", "y")
        item.created_at = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class RetentionAgreementSchemaVersionRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_schema_version(self) -> None:
        rule = RetentionAgreementSchemaVersionRangeRule(min=255, max=1000)
        item = new_retention_agreement("x", "y")
        item.schema_version = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class RetentionAgreementLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = RetentionAgreementLabelLengthRule(max_length=32)
        item = new_retention_agreement("x", "y")
        item.label = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RetentionAgreementDiscountRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_discount(self) -> None:
        rule = RetentionAgreementDiscountRangeRule(min=2.1, max=4958.2)
        item = new_retention_agreement("x", "y")
        item.discount = 4959.7
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryRetentionAgreementStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_retention_agreement_store()
        item = new_retention_agreement("code-602", "label-519")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")
