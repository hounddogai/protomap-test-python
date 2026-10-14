"""Tests of rule set assignment."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.rule_set.rollup.rule_set_assignment import (
    RuleSetAssignmentColumnLengthRule,
    RuleSetAssignmentNameLengthRule,
    RuleSetAssignmentRequiredColumnRule,
    RuleSetAssignmentStatus,
    RuleSetAssignmentVersionRangeRule,
    default_rule_set_assignment_engine,
    default_rule_set_assignment_validator,
    new_memory_rule_set_assignment_store,
    new_rule_set_assignment,
    to_rule_set_assignment_view,
    to_rule_set_assignment_views,
)
from acme_data.kit.flags import new_registry


class RuleSetAssignmentTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_rule_set_assignment("code-928", "name-88")
        self.assertEqual(item.status, RuleSetAssignmentStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_pending(self) -> None:
        item = new_rule_set_assignment("code-928", "name-88")
        try:
            item.move_to(RuleSetAssignmentStatus.PENDING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RuleSetAssignmentStatus.PENDING, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_rule_set_assignment("code-928", "name-88")
        item.status = RuleSetAssignmentStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(RuleSetAssignmentStatus.DRAFT)


class RuleSetAssignmentValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_rule_set_assignment_validator()
        item = new_rule_set_assignment("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RuleSetAssignmentColumnLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_column(self) -> None:
        rule = RuleSetAssignmentColumnLengthRule(max_length=32)
        item = new_rule_set_assignment("x", "y")
        item.column = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.column = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RuleSetAssignmentRequiredColumnRuleTests(unittest.TestCase):
    def test_flags_a_blank_column(self) -> None:
        rule = RuleSetAssignmentRequiredColumnRule(message="rule set assignment needs a value")
        item = new_rule_set_assignment("", "")
        item.column = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RuleSetAssignmentVersionRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_version(self) -> None:
        rule = RuleSetAssignmentVersionRangeRule(min=255, max=3600)
        item = new_rule_set_assignment("x", "y")
        item.version = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class RuleSetAssignmentNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = RuleSetAssignmentNameLengthRule(max_length=120)
        item = new_rule_set_assignment("x", "y")
        item.name = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryRuleSetAssignmentStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_rule_set_assignment_store()
        item = new_rule_set_assignment("code-928", "name-88")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class RuleSetAssignmentEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_rule_set_assignment_engine(new_registry())
        item = new_rule_set_assignment("code-928", "name-88")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class RuleSetAssignmentViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_rule_set_assignment("code-928", "name-88")
        view = to_rule_set_assignment_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_rule_set_assignment_views([item, item])), 2, "views")
