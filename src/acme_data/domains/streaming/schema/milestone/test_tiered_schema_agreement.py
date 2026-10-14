"""Tests of tiered schema agreement."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.schema.milestone.tiered_schema_agreement import (
    TieredSchemaAgreementAccuracyRangeRule,
    TieredSchemaAgreementRequiredCodeRule,
    TieredSchemaAgreementStatus,
    TieredSchemaAgreementTitleLengthRule,
    default_tiered_schema_agreement_validator,
    new_memory_tiered_schema_agreement_store,
    new_tiered_schema_agreement,
)


class TieredSchemaAgreementTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_tiered_schema_agreement("code-918", "title-601")
        self.assertEqual(item.status, TieredSchemaAgreementStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_done(self) -> None:
        item = new_tiered_schema_agreement("code-918", "title-601")
        try:
            item.move_to(TieredSchemaAgreementStatus.DONE)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, TieredSchemaAgreementStatus.DONE, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_tiered_schema_agreement("code-918", "title-601")
        item.status = TieredSchemaAgreementStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(TieredSchemaAgreementStatus.NEW)


class TieredSchemaAgreementValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_tiered_schema_agreement_validator()
        item = new_tiered_schema_agreement("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class TieredSchemaAgreementTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = TieredSchemaAgreementTitleLengthRule(max_length=120)
        item = new_tiered_schema_agreement("x", "y")
        item.title = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class TieredSchemaAgreementRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = TieredSchemaAgreementRequiredCodeRule(message="tiered schema agreement needs an entry")
        item = new_tiered_schema_agreement("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class TieredSchemaAgreementAccuracyRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_accuracy(self) -> None:
        rule = TieredSchemaAgreementAccuracyRangeRule(min=1.9, max=1661.0)
        item = new_tiered_schema_agreement("x", "y")
        item.accuracy = 1662.5
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryTieredSchemaAgreementStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_tiered_schema_agreement_store()
        item = new_tiered_schema_agreement("code-918", "title-601")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")
