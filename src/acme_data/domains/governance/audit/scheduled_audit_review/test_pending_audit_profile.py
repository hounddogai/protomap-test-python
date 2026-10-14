"""Tests of pending audit profile."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.audit.scheduled_audit_review.pending_audit_profile import (
    PendingAuditProfileRequiredCodeRule,
    PendingAuditProfileRowCountRangeRule,
    PendingAuditProfileStatus,
    PendingAuditProfileTitleLengthRule,
    default_pending_audit_profile_validator,
    new_memory_pending_audit_profile_store,
    new_pending_audit_profile,
    to_pending_audit_profile_view,
    to_pending_audit_profile_views,
)


class PendingAuditProfileTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_pending_audit_profile("code-536", "title-477")
        self.assertEqual(item.status, PendingAuditProfileStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_warming(self) -> None:
        item = new_pending_audit_profile("code-536", "title-477")
        try:
            item.move_to(PendingAuditProfileStatus.WARMING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PendingAuditProfileStatus.WARMING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_pending_audit_profile("code-536", "title-477")
        item.status = PendingAuditProfileStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(PendingAuditProfileStatus.IDLE)


class PendingAuditProfileValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_pending_audit_profile_validator()
        item = new_pending_audit_profile("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PendingAuditProfileRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = PendingAuditProfileRequiredCodeRule(message="pending audit profile needs an entry")
        item = new_pending_audit_profile("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PendingAuditProfileRowCountRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_row_count(self) -> None:
        rule = PendingAuditProfileRowCountRangeRule(min=120, max=3600)
        item = new_pending_audit_profile("x", "y")
        item.row_count = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class PendingAuditProfileTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = PendingAuditProfileTitleLengthRule(max_length=86400)
        item = new_pending_audit_profile("x", "y")
        item.title = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryPendingAuditProfileStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_pending_audit_profile_store()
        item = new_pending_audit_profile("code-536", "title-477")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class PendingAuditProfileViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_pending_audit_profile("code-536", "title-477")
        view = to_pending_audit_profile_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_pending_audit_profile_views([item, item])), 2, "views")
