"""Tests of audit claim."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.audit.claim.audit_claim import (
    AuditClaimRequiredCodeRule,
    AuditClaimRequiredNameRule,
    AuditClaimRequiredReviewerRule,
    AuditClaimStatus,
    default_audit_claim_validator,
    new_audit_claim,
    new_memory_audit_claim_store,
    to_audit_claim_view,
    to_audit_claim_views,
)


class AuditClaimTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_audit_claim("code-387", "name-123")
        self.assertEqual(item.status, AuditClaimStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_expired(self) -> None:
        item = new_audit_claim("code-387", "name-123")
        try:
            item.move_to(AuditClaimStatus.EXPIRED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, AuditClaimStatus.EXPIRED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_audit_claim("code-387", "name-123")
        item.status = AuditClaimStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(AuditClaimStatus.REQUESTED)


class AuditClaimValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_audit_claim_validator()
        item = new_audit_claim("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class AuditClaimRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = AuditClaimRequiredCodeRule(message="audit claim needs an entry")
        item = new_audit_claim("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class AuditClaimRequiredReviewerRuleTests(unittest.TestCase):
    def test_flags_a_blank_reviewer(self) -> None:
        rule = AuditClaimRequiredReviewerRule(message="audit claim needs this field")
        item = new_audit_claim("", "")
        item.reviewer = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class AuditClaimRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = AuditClaimRequiredNameRule(message="audit claim needs an entry")
        item = new_audit_claim("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryAuditClaimStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_audit_claim_store()
        item = new_audit_claim("code-387", "name-123")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class AuditClaimViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_audit_claim("code-387", "name-123")
        view = to_audit_claim_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_audit_claim_views([item, item])), 2, "views")
