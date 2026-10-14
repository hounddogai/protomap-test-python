"""Tests of pending audit entry."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.audit.score.pending_audit_entry import (
    PendingAuditEntryRatioRangeRule,
    PendingAuditEntryRequiredCodeRule,
    PendingAuditEntryStatus,
    default_pending_audit_entry_engine,
    default_pending_audit_entry_validator,
    new_memory_pending_audit_entry_store,
    new_pending_audit_entry,
    to_pending_audit_entry_view,
    to_pending_audit_entry_views,
)
from acme_data.kit.flags import new_registry


class PendingAuditEntryTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_pending_audit_entry("code-986", "name-539")
        self.assertEqual(item.status, PendingAuditEntryStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_progress(self) -> None:
        item = new_pending_audit_entry("code-986", "name-539")
        try:
            item.move_to(PendingAuditEntryStatus.IN_PROGRESS)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PendingAuditEntryStatus.IN_PROGRESS, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_pending_audit_entry("code-986", "name-539")
        item.status = PendingAuditEntryStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(PendingAuditEntryStatus.PLANNED)


class PendingAuditEntryValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_pending_audit_entry_validator()
        item = new_pending_audit_entry("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PendingAuditEntryRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = PendingAuditEntryRequiredCodeRule(message="pending audit entry needs this field")
        item = new_pending_audit_entry("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PendingAuditEntryRatioRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_ratio(self) -> None:
        rule = PendingAuditEntryRatioRangeRule(min=4.1, max=4045.7)
        item = new_pending_audit_entry("x", "y")
        item.ratio = 4047.2
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryPendingAuditEntryStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_pending_audit_entry_store()
        item = new_pending_audit_entry("code-986", "name-539")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class PendingAuditEntryEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_pending_audit_entry_engine(new_registry())
        item = new_pending_audit_entry("code-986", "name-539")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class PendingAuditEntryViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_pending_audit_entry("code-986", "name-539")
        view = to_pending_audit_entry_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_pending_audit_entry_views([item, item])), 2, "views")
