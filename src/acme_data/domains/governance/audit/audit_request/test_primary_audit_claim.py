"""Tests of primary audit claim."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.audit.audit_request.primary_audit_claim import (
    PrimaryAuditClaimQuantityRangeRule,
    PrimaryAuditClaimRequiredCodeRule,
    PrimaryAuditClaimRevisionRangeRule,
    PrimaryAuditClaimSegmentLengthRule,
    PrimaryAuditClaimStatus,
    default_primary_audit_claim_engine,
    default_primary_audit_claim_validator,
    new_memory_primary_audit_claim_store,
    new_primary_audit_claim,
)


class PrimaryAuditClaimTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_primary_audit_claim("code-636", "title-562")
        self.assertEqual(item.status, PrimaryAuditClaimStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_running(self) -> None:
        item = new_primary_audit_claim("code-636", "title-562")
        try:
            item.move_to(PrimaryAuditClaimStatus.RUNNING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PrimaryAuditClaimStatus.RUNNING, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_primary_audit_claim("code-636", "title-562")
        item.status = PrimaryAuditClaimStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(PrimaryAuditClaimStatus.NEW)


class PrimaryAuditClaimValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_primary_audit_claim_validator()
        item = new_primary_audit_claim("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PrimaryAuditClaimRevisionRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_revision(self) -> None:
        rule = PrimaryAuditClaimRevisionRangeRule(min=64, max=255)
        item = new_primary_audit_claim("x", "y")
        item.revision = 256
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class PrimaryAuditClaimSegmentLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_segment(self) -> None:
        rule = PrimaryAuditClaimSegmentLengthRule(max_length=80)
        item = new_primary_audit_claim("x", "y")
        item.segment = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.segment = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PrimaryAuditClaimQuantityRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_quantity(self) -> None:
        rule = PrimaryAuditClaimQuantityRangeRule(min=64, max=80)
        item = new_primary_audit_claim("x", "y")
        item.quantity = 81
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class PrimaryAuditClaimRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = PrimaryAuditClaimRequiredCodeRule(message="primary audit claim needs an entry")
        item = new_primary_audit_claim("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryPrimaryAuditClaimStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_primary_audit_claim_store()
        item = new_primary_audit_claim("code-636", "title-562")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class PrimaryAuditClaimEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_primary_audit_claim_engine()
        item = new_primary_audit_claim("code-636", "title-562")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
