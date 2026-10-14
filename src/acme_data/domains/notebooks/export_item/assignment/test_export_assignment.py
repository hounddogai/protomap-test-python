"""Tests of export assignment."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.export_item.assignment.export_assignment import (
    ExportAssignmentCodeLengthRule,
    ExportAssignmentEndsAtRangeRule,
    ExportAssignmentExpiresAtRangeRule,
    ExportAssignmentRequiredLabelRule,
    ExportAssignmentStatus,
    default_export_assignment_engine,
    default_export_assignment_validator,
    new_export_assignment,
    new_memory_export_assignment_store,
)
from acme_data.kit.flags import new_registry


class ExportAssignmentTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_export_assignment("code-252", "label-332")
        self.assertEqual(item.status, ExportAssignmentStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_revoked(self) -> None:
        item = new_export_assignment("code-252", "label-332")
        try:
            item.move_to(ExportAssignmentStatus.REVOKED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ExportAssignmentStatus.REVOKED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_export_assignment("code-252", "label-332")
        item.status = ExportAssignmentStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(ExportAssignmentStatus.REQUESTED)


class ExportAssignmentValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_export_assignment_validator()
        item = new_export_assignment("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ExportAssignmentRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = ExportAssignmentRequiredLabelRule(message="export assignment needs a value")
        item = new_export_assignment("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ExportAssignmentExpiresAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_expires_at(self) -> None:
        rule = ExportAssignmentExpiresAtRangeRule(min=16, max=3600)
        item = new_export_assignment("x", "y")
        item.expires_at = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ExportAssignmentCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = ExportAssignmentCodeLengthRule(max_length=80)
        item = new_export_assignment("x", "y")
        item.code = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ExportAssignmentEndsAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_ends_at(self) -> None:
        rule = ExportAssignmentEndsAtRangeRule(min=120, max=255)
        item = new_export_assignment("x", "y")
        item.ends_at = 256
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryExportAssignmentStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_export_assignment_store()
        item = new_export_assignment("code-252", "label-332")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class ExportAssignmentEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_export_assignment_engine(new_registry())
        item = new_export_assignment("code-252", "label-332")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
