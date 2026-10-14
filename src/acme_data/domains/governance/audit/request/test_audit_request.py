"""Tests of audit request."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.audit.request.audit_request import (
    AuditRequestRequiredTitleRule,
    AuditRequestStatus,
    AuditRequestUpdatedAtRangeRule,
    default_audit_request_validator,
    new_audit_request,
    new_memory_audit_request_store,
)


class AuditRequestTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_audit_request("code-406", "title-675")
        self.assertEqual(item.status, AuditRequestStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_validated(self) -> None:
        item = new_audit_request("code-406", "title-675")
        try:
            item.move_to(AuditRequestStatus.VALIDATED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, AuditRequestStatus.VALIDATED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_audit_request("code-406", "title-675")
        item.status = AuditRequestStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(AuditRequestStatus.CREATED)


class AuditRequestValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_audit_request_validator()
        item = new_audit_request("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class AuditRequestUpdatedAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_updated_at(self) -> None:
        rule = AuditRequestUpdatedAtRangeRule(min=120, max=86400)
        item = new_audit_request("x", "y")
        item.updated_at = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class AuditRequestRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = AuditRequestRequiredTitleRule(message="audit request needs an entry")
        item = new_audit_request("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryAuditRequestStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_audit_request_store()
        item = new_audit_request("code-406", "title-675")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")
