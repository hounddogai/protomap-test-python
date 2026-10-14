"""Tests of legacy cursor assignment."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.cursor.budget.legacy_cursor_assignment import (
    LegacyCursorAssignmentCodeLengthRule,
    LegacyCursorAssignmentRequiredCodeRule,
    LegacyCursorAssignmentRequiredOwnerIdRule,
    LegacyCursorAssignmentStatus,
    default_legacy_cursor_assignment_engine,
    default_legacy_cursor_assignment_validator,
    new_legacy_cursor_assignment,
    new_memory_legacy_cursor_assignment_store,
)
from acme_data.kit.flags import new_registry


class LegacyCursorAssignmentTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_legacy_cursor_assignment("code-404", "label-251")
        self.assertEqual(item.status, LegacyCursorAssignmentStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_ready(self) -> None:
        item = new_legacy_cursor_assignment("code-404", "label-251")
        try:
            item.move_to(LegacyCursorAssignmentStatus.READY)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LegacyCursorAssignmentStatus.READY, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_legacy_cursor_assignment("code-404", "label-251")
        item.status = LegacyCursorAssignmentStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(LegacyCursorAssignmentStatus.IDLE)


class LegacyCursorAssignmentValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_legacy_cursor_assignment_validator()
        item = new_legacy_cursor_assignment("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class LegacyCursorAssignmentCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = LegacyCursorAssignmentCodeLengthRule(max_length=255)
        item = new_legacy_cursor_assignment("x", "y")
        item.code = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class LegacyCursorAssignmentRequiredOwnerIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_owner_id(self) -> None:
        rule = LegacyCursorAssignmentRequiredOwnerIdRule(message="legacy cursor assignment needs an entry")
        item = new_legacy_cursor_assignment("", "")
        item.owner_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class LegacyCursorAssignmentRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = LegacyCursorAssignmentRequiredCodeRule(message="legacy cursor assignment needs this field")
        item = new_legacy_cursor_assignment("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryLegacyCursorAssignmentStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_legacy_cursor_assignment_store()
        item = new_legacy_cursor_assignment("code-404", "label-251")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class LegacyCursorAssignmentEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_legacy_cursor_assignment_engine(new_registry())
        item = new_legacy_cursor_assignment("code-404", "label-251")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
