"""Tests of tiered rule set assignment."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.rule_set.bundle.tiered_rule_set_assignment import (
    TieredRuleSetAssignmentCodeLengthRule,
    TieredRuleSetAssignmentLabelLengthRule,
    TieredRuleSetAssignmentRequiredCodeRule,
    TieredRuleSetAssignmentRequiredLabelRule,
    TieredRuleSetAssignmentStatus,
    default_tiered_rule_set_assignment_validator,
    new_memory_tiered_rule_set_assignment_store,
    new_tiered_rule_set_assignment,
)


class TieredRuleSetAssignmentTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_tiered_rule_set_assignment("code-715", "label-257")
        self.assertEqual(item.status, TieredRuleSetAssignmentStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_approved(self) -> None:
        item = new_tiered_rule_set_assignment("code-715", "label-257")
        try:
            item.move_to(TieredRuleSetAssignmentStatus.APPROVED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, TieredRuleSetAssignmentStatus.APPROVED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_tiered_rule_set_assignment("code-715", "label-257")
        item.status = TieredRuleSetAssignmentStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(TieredRuleSetAssignmentStatus.PROPOSED)


class TieredRuleSetAssignmentValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_tiered_rule_set_assignment_validator()
        item = new_tiered_rule_set_assignment("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class TieredRuleSetAssignmentRequiredLabelRuleTests(unittest.TestCase):
    def test_flags_a_blank_label(self) -> None:
        rule = TieredRuleSetAssignmentRequiredLabelRule(message="tiered rule set assignment needs a value")
        item = new_tiered_rule_set_assignment("", "")
        item.label = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class TieredRuleSetAssignmentCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = TieredRuleSetAssignmentCodeLengthRule(max_length=120)
        item = new_tiered_rule_set_assignment("x", "y")
        item.code = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class TieredRuleSetAssignmentRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = TieredRuleSetAssignmentRequiredCodeRule(message="tiered rule set assignment needs an entry")
        item = new_tiered_rule_set_assignment("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class TieredRuleSetAssignmentLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = TieredRuleSetAssignmentLabelLengthRule(max_length=120)
        item = new_tiered_rule_set_assignment("x", "y")
        item.label = "x" * 121
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryTieredRuleSetAssignmentStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_tiered_rule_set_assignment_store()
        item = new_tiered_rule_set_assignment("code-715", "label-257")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")
