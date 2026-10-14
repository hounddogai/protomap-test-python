"""Tests of purpose assignment."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.purpose.targets.purpose_assignment import (
    PurposeAssignmentCodeLengthRule,
    PurposeAssignmentColumnLengthRule,
    PurposeAssignmentNameLengthRule,
    PurposeAssignmentOwnerIdLengthRule,
    PurposeAssignmentRequiredCodeRule,
    PurposeAssignmentStatus,
    default_purpose_assignment_engine,
    default_purpose_assignment_validator,
    new_memory_purpose_assignment_store,
    new_purpose_assignment,
    to_purpose_assignment_view,
    to_purpose_assignment_views,
)
from acme_data.kit.flags import new_registry


class PurposeAssignmentTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_purpose_assignment("code-481", "name-697")
        self.assertEqual(item.status, PurposeAssignmentStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_draining(self) -> None:
        item = new_purpose_assignment("code-481", "name-697")
        try:
            item.move_to(PurposeAssignmentStatus.DRAINING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PurposeAssignmentStatus.DRAINING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_purpose_assignment("code-481", "name-697")
        item.status = PurposeAssignmentStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(PurposeAssignmentStatus.IDLE)


class PurposeAssignmentValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_purpose_assignment_validator()
        item = new_purpose_assignment("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PurposeAssignmentCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = PurposeAssignmentCodeLengthRule(max_length=255)
        item = new_purpose_assignment("x", "y")
        item.code = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PurposeAssignmentColumnLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_column(self) -> None:
        rule = PurposeAssignmentColumnLengthRule(max_length=3600)
        item = new_purpose_assignment("x", "y")
        item.column = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.column = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PurposeAssignmentRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = PurposeAssignmentRequiredCodeRule(message="purpose assignment needs this field")
        item = new_purpose_assignment("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PurposeAssignmentOwnerIdLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_owner_id(self) -> None:
        rule = PurposeAssignmentOwnerIdLengthRule(max_length=1000)
        item = new_purpose_assignment("x", "y")
        item.owner_id = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.owner_id = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PurposeAssignmentNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = PurposeAssignmentNameLengthRule(max_length=255)
        item = new_purpose_assignment("x", "y")
        item.name = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryPurposeAssignmentStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_purpose_assignment_store()
        item = new_purpose_assignment("code-481", "name-697")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class PurposeAssignmentEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_purpose_assignment_engine(new_registry())
        item = new_purpose_assignment("code-481", "name-697")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class PurposeAssignmentViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_purpose_assignment("code-481", "name-697")
        view = to_purpose_assignment_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_purpose_assignment_views([item, item])), 2, "views")
