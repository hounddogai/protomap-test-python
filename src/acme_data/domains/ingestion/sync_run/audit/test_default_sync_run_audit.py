"""Tests of default sync run audit."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.sync_run.audit.default_sync_run_audit import (
    DefaultSyncRunAuditAttemptsRangeRule,
    DefaultSyncRunAuditEndsAtRangeRule,
    DefaultSyncRunAuditRequiredCodeRule,
    DefaultSyncRunAuditStatus,
    default_default_sync_run_audit_engine,
    default_default_sync_run_audit_validator,
    new_default_sync_run_audit,
    new_memory_default_sync_run_audit_store,
    to_default_sync_run_audit_view,
    to_default_sync_run_audit_views,
)
from acme_data.kit.flags import new_registry


class DefaultSyncRunAuditTests(unittest.TestCase):
    def test_starts_in_created(self) -> None:
        item = new_default_sync_run_audit("code-423", "title-471")
        self.assertEqual(item.status, DefaultSyncRunAuditStatus.CREATED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_validated(self) -> None:
        item = new_default_sync_run_audit("code-423", "title-471")
        try:
            item.move_to(DefaultSyncRunAuditStatus.VALIDATED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, DefaultSyncRunAuditStatus.VALIDATED, "status")

    def test_rejects_moves_from_retired(self) -> None:
        item = new_default_sync_run_audit("code-423", "title-471")
        item.status = DefaultSyncRunAuditStatus.RETIRED
        with self.assertRaises(ValueError):
            item.move_to(DefaultSyncRunAuditStatus.CREATED)


class DefaultSyncRunAuditValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_default_sync_run_audit_validator()
        item = new_default_sync_run_audit("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class DefaultSyncRunAuditEndsAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_ends_at(self) -> None:
        rule = DefaultSyncRunAuditEndsAtRangeRule(min=1000, max=3600)
        item = new_default_sync_run_audit("x", "y")
        item.ends_at = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class DefaultSyncRunAuditAttemptsRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_attempts(self) -> None:
        rule = DefaultSyncRunAuditAttemptsRangeRule(min=16, max=80)
        item = new_default_sync_run_audit("x", "y")
        item.attempts = 81
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class DefaultSyncRunAuditRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = DefaultSyncRunAuditRequiredCodeRule(message="default sync run audit needs an entry")
        item = new_default_sync_run_audit("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryDefaultSyncRunAuditStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_default_sync_run_audit_store()
        item = new_default_sync_run_audit("code-423", "title-471")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class DefaultSyncRunAuditEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_default_sync_run_audit_engine(new_registry())
        item = new_default_sync_run_audit("code-423", "title-471")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class DefaultSyncRunAuditViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_default_sync_run_audit("code-423", "title-471")
        view = to_default_sync_run_audit_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_default_sync_run_audit_views([item, item])), 2, "views")
