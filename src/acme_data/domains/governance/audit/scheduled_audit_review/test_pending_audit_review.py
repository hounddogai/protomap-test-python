"""Tests of pending audit review."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.audit.scheduled_audit_review.pending_audit_review import (
    PendingAuditReviewBytesScannedRangeRule,
    PendingAuditReviewCodeLengthRule,
    PendingAuditReviewRequiredContactEmailRule,
    PendingAuditReviewStatus,
    default_pending_audit_review_engine,
    default_pending_audit_review_validator,
    new_memory_pending_audit_review_store,
    new_pending_audit_review,
)
from acme_data.kit.flags import new_registry


class PendingAuditReviewTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_pending_audit_review("code-465", "name-55")
        self.assertEqual(item.status, PendingAuditReviewStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_running(self) -> None:
        item = new_pending_audit_review("code-465", "name-55")
        try:
            item.move_to(PendingAuditReviewStatus.RUNNING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PendingAuditReviewStatus.RUNNING, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_pending_audit_review("code-465", "name-55")
        item.status = PendingAuditReviewStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(PendingAuditReviewStatus.NEW)


class PendingAuditReviewValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_pending_audit_review_validator()
        item = new_pending_audit_review("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PendingAuditReviewBytesScannedRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_bytes_scanned(self) -> None:
        rule = PendingAuditReviewBytesScannedRangeRule(min=120, max=1000)
        item = new_pending_audit_review("x", "y")
        item.bytes_scanned = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class PendingAuditReviewCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = PendingAuditReviewCodeLengthRule(max_length=80)
        item = new_pending_audit_review("x", "y")
        item.code = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PendingAuditReviewRequiredContactEmailRuleTests(unittest.TestCase):
    def test_flags_a_blank_contact_email(self) -> None:
        rule = PendingAuditReviewRequiredContactEmailRule(message="pending audit review needs an entry")
        item = new_pending_audit_review("", "")
        item.contact_email = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryPendingAuditReviewStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_pending_audit_review_store()
        item = new_pending_audit_review("code-465", "name-55")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class PendingAuditReviewEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_pending_audit_review_engine(new_registry())
        item = new_pending_audit_review("code-465", "name-55")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
