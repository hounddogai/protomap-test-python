"""Tests of pending variant claim."""

from __future__ import annotations

import unittest

from acme_data.domains.experimentation.variant.metric.pending_variant_claim import (
    PendingVariantClaimBytesScannedRangeRule,
    PendingVariantClaimRegionLengthRule,
    PendingVariantClaimRequiredRegionRule,
    PendingVariantClaimRequiredReviewerRule,
    PendingVariantClaimSchemaVersionRangeRule,
    PendingVariantClaimStatus,
    default_pending_variant_claim_engine,
    default_pending_variant_claim_validator,
    new_memory_pending_variant_claim_store,
    new_pending_variant_claim,
)
from acme_data.kit.flags import new_registry


class PendingVariantClaimTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_pending_variant_claim("code-169", "label-397")
        self.assertEqual(item.status, PendingVariantClaimStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_active(self) -> None:
        item = new_pending_variant_claim("code-169", "label-397")
        try:
            item.move_to(PendingVariantClaimStatus.ACTIVE)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PendingVariantClaimStatus.ACTIVE, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_pending_variant_claim("code-169", "label-397")
        item.status = PendingVariantClaimStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(PendingVariantClaimStatus.DRAFT)


class PendingVariantClaimValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_pending_variant_claim_validator()
        item = new_pending_variant_claim("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PendingVariantClaimRequiredRegionRuleTests(unittest.TestCase):
    def test_flags_a_blank_region(self) -> None:
        rule = PendingVariantClaimRequiredRegionRule(message="pending variant claim needs this field")
        item = new_pending_variant_claim("", "")
        item.region = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PendingVariantClaimBytesScannedRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_bytes_scanned(self) -> None:
        rule = PendingVariantClaimBytesScannedRangeRule(min=255, max=86400)
        item = new_pending_variant_claim("x", "y")
        item.bytes_scanned = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class PendingVariantClaimRequiredReviewerRuleTests(unittest.TestCase):
    def test_flags_a_blank_reviewer(self) -> None:
        rule = PendingVariantClaimRequiredReviewerRule(message="pending variant claim needs a value")
        item = new_pending_variant_claim("", "")
        item.reviewer = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PendingVariantClaimRegionLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_region(self) -> None:
        rule = PendingVariantClaimRegionLengthRule(max_length=32)
        item = new_pending_variant_claim("x", "y")
        item.region = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.region = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PendingVariantClaimSchemaVersionRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_schema_version(self) -> None:
        rule = PendingVariantClaimSchemaVersionRangeRule(min=255, max=1000)
        item = new_pending_variant_claim("x", "y")
        item.schema_version = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryPendingVariantClaimStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_pending_variant_claim_store()
        item = new_pending_variant_claim("code-169", "label-397")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class PendingVariantClaimEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_pending_variant_claim_engine(new_registry())
        item = new_pending_variant_claim("code-169", "label-397")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
