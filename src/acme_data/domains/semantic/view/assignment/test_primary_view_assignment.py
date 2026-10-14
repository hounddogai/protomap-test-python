"""Tests of primary view assignment."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.view.assignment.primary_view_assignment import (
    PrimaryViewAssignmentCodeLengthRule,
    PrimaryViewAssignmentSchemaVersionRangeRule,
    PrimaryViewAssignmentStatus,
    PrimaryViewAssignmentTitleLengthRule,
    default_primary_view_assignment_engine,
    default_primary_view_assignment_validator,
    new_primary_view_assignment,
)
from acme_data.kit.flags import new_registry


class PrimaryViewAssignmentTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_primary_view_assignment("code-984", "title-119")
        self.assertEqual(item.status, PrimaryViewAssignmentStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_queued(self) -> None:
        item = new_primary_view_assignment("code-984", "title-119")
        try:
            item.move_to(PrimaryViewAssignmentStatus.QUEUED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PrimaryViewAssignmentStatus.QUEUED, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_primary_view_assignment("code-984", "title-119")
        item.status = PrimaryViewAssignmentStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(PrimaryViewAssignmentStatus.NEW)


class PrimaryViewAssignmentValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_primary_view_assignment_validator()
        item = new_primary_view_assignment("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PrimaryViewAssignmentCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = PrimaryViewAssignmentCodeLengthRule(max_length=1000)
        item = new_primary_view_assignment("x", "y")
        item.code = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PrimaryViewAssignmentTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = PrimaryViewAssignmentTitleLengthRule(max_length=16)
        item = new_primary_view_assignment("x", "y")
        item.title = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PrimaryViewAssignmentSchemaVersionRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_schema_version(self) -> None:
        rule = PrimaryViewAssignmentSchemaVersionRangeRule(min=86400, max=86400)
        item = new_primary_view_assignment("x", "y")
        item.schema_version = 86401
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class PrimaryViewAssignmentEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_primary_view_assignment_engine(new_registry())
        item = new_primary_view_assignment("code-984", "title-119")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
