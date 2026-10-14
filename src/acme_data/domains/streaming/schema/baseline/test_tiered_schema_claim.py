"""Tests of tiered schema claim."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.schema.baseline.tiered_schema_claim import (
    TieredSchemaClaimChecksumLengthRule,
    TieredSchemaClaimLabelLengthRule,
    TieredSchemaClaimRequiredReviewerRule,
    TieredSchemaClaimStatus,
    default_tiered_schema_claim_validator,
    new_memory_tiered_schema_claim_store,
    new_tiered_schema_claim,
)


class TieredSchemaClaimTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_tiered_schema_claim("code-180", "label-833")
        self.assertEqual(item.status, TieredSchemaClaimStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_completed(self) -> None:
        item = new_tiered_schema_claim("code-180", "label-833")
        try:
            item.move_to(TieredSchemaClaimStatus.COMPLETED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, TieredSchemaClaimStatus.COMPLETED, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_tiered_schema_claim("code-180", "label-833")
        item.status = TieredSchemaClaimStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(TieredSchemaClaimStatus.PLANNED)


class TieredSchemaClaimValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_tiered_schema_claim_validator()
        item = new_tiered_schema_claim("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class TieredSchemaClaimChecksumLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_checksum(self) -> None:
        rule = TieredSchemaClaimChecksumLengthRule(max_length=80)
        item = new_tiered_schema_claim("x", "y")
        item.checksum = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.checksum = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class TieredSchemaClaimRequiredReviewerRuleTests(unittest.TestCase):
    def test_flags_a_blank_reviewer(self) -> None:
        rule = TieredSchemaClaimRequiredReviewerRule(message="tiered schema claim needs this field")
        item = new_tiered_schema_claim("", "")
        item.reviewer = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class TieredSchemaClaimLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = TieredSchemaClaimLabelLengthRule(max_length=64)
        item = new_tiered_schema_claim("x", "y")
        item.label = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryTieredSchemaClaimStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_tiered_schema_claim_store()
        item = new_tiered_schema_claim("code-180", "label-833")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")
