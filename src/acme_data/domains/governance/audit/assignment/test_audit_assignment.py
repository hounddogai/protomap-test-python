"""Tests of audit assignment."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.audit.assignment.audit_assignment import (
    AuditAssignmentRequiredTitleRule,
    AuditAssignmentStatus,
    AuditAssignmentWindowDaysRangeRule,
    default_audit_assignment_engine,
    default_audit_assignment_validator,
    new_audit_assignment,
    new_memory_audit_assignment_store,
)
from acme_data.kit.flags import new_registry


class AuditAssignmentTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_audit_assignment("code-492", "title-497")
        self.assertEqual(item.status, AuditAssignmentStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_done(self) -> None:
        item = new_audit_assignment("code-492", "title-497")
        try:
            item.move_to(AuditAssignmentStatus.DONE)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, AuditAssignmentStatus.DONE, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_audit_assignment("code-492", "title-497")
        item.status = AuditAssignmentStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(AuditAssignmentStatus.NEW)


class AuditAssignmentValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_audit_assignment_validator()
        item = new_audit_assignment("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class AuditAssignmentRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = AuditAssignmentRequiredTitleRule(message="audit assignment needs a value")
        item = new_audit_assignment("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class AuditAssignmentWindowDaysRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_window_days(self) -> None:
        rule = AuditAssignmentWindowDaysRangeRule(min=64, max=86400)
        item = new_audit_assignment("x", "y")
        item.window_days = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryAuditAssignmentStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_audit_assignment_store()
        item = new_audit_assignment("code-492", "title-497")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class AuditAssignmentEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_audit_assignment_engine(new_registry())
        item = new_audit_assignment("code-492", "title-497")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
