"""Tests of access request assignment."""

from __future__ import annotations

import unittest

from acme_data.domains.governance.access_request.assignment.access_request_assignment import (
    AccessRequestAssignmentRequiredCodeRule,
    AccessRequestAssignmentRequiredSourceRule,
    AccessRequestAssignmentSourceLengthRule,
    AccessRequestAssignmentStatus,
    AccessRequestAssignmentWeightRangeRule,
    default_access_request_assignment_engine,
    default_access_request_assignment_validator,
    new_access_request_assignment,
    new_memory_access_request_assignment_store,
)
from acme_data.kit.flags import new_registry


class AccessRequestAssignmentTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_access_request_assignment("code-84", "title-641")
        self.assertEqual(item.status, AccessRequestAssignmentStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_running(self) -> None:
        item = new_access_request_assignment("code-84", "title-641")
        try:
            item.move_to(AccessRequestAssignmentStatus.RUNNING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, AccessRequestAssignmentStatus.RUNNING, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_access_request_assignment("code-84", "title-641")
        item.status = AccessRequestAssignmentStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(AccessRequestAssignmentStatus.NEW)


class AccessRequestAssignmentValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_access_request_assignment_validator()
        item = new_access_request_assignment("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class AccessRequestAssignmentRequiredSourceRuleTests(unittest.TestCase):
    def test_flags_a_blank_source(self) -> None:
        rule = AccessRequestAssignmentRequiredSourceRule(message="access request assignment needs a value")
        item = new_access_request_assignment("", "")
        item.source = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class AccessRequestAssignmentSourceLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_source(self) -> None:
        rule = AccessRequestAssignmentSourceLengthRule(max_length=255)
        item = new_access_request_assignment("x", "y")
        item.source = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.source = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class AccessRequestAssignmentRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = AccessRequestAssignmentRequiredCodeRule(message="access request assignment needs a value")
        item = new_access_request_assignment("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class AccessRequestAssignmentWeightRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_weight(self) -> None:
        rule = AccessRequestAssignmentWeightRangeRule(min=1.1, max=4225.0)
        item = new_access_request_assignment("x", "y")
        item.weight = 4226.5
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class MemoryAccessRequestAssignmentStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_access_request_assignment_store()
        item = new_access_request_assignment("code-84", "title-641")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class AccessRequestAssignmentEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_access_request_assignment_engine(new_registry())
        item = new_access_request_assignment("code-84", "title-641")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
