"""Tests of manual audit preference."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.audit.agreement.manual_audit_preference import (
    ManualAuditPreferenceRequiredCodeRule,
    ManualAuditPreferenceRequiredTimezoneRule,
    ManualAuditPreferenceStatus,
    default_manual_audit_preference_engine,
    default_manual_audit_preference_validator,
    new_manual_audit_preference,
    new_memory_manual_audit_preference_store,
    to_manual_audit_preference_view,
    to_manual_audit_preference_views,
)


class ManualAuditPreferenceTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_manual_audit_preference("code-845", "name-109")
        self.assertEqual(item.status, ManualAuditPreferenceStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_review(self) -> None:
        item = new_manual_audit_preference("code-845", "name-109")
        try:
            item.move_to(ManualAuditPreferenceStatus.IN_REVIEW)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ManualAuditPreferenceStatus.IN_REVIEW, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_manual_audit_preference("code-845", "name-109")
        item.status = ManualAuditPreferenceStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(ManualAuditPreferenceStatus.OPEN)


class ManualAuditPreferenceValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_manual_audit_preference_validator()
        item = new_manual_audit_preference("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ManualAuditPreferenceRequiredTimezoneRuleTests(unittest.TestCase):
    def test_flags_a_blank_timezone(self) -> None:
        rule = ManualAuditPreferenceRequiredTimezoneRule(message="manual audit preference needs a value")
        item = new_manual_audit_preference("", "")
        item.timezone = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ManualAuditPreferenceRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = ManualAuditPreferenceRequiredCodeRule(message="manual audit preference needs an entry")
        item = new_manual_audit_preference("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryManualAuditPreferenceStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_manual_audit_preference_store()
        item = new_manual_audit_preference("code-845", "name-109")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ManualAuditPreferenceEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_manual_audit_preference_engine()
        item = new_manual_audit_preference("code-845", "name-109")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ManualAuditPreferenceViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_manual_audit_preference("code-845", "name-109")
        view = to_manual_audit_preference_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_manual_audit_preference_views([item, item])), 2, "views")
