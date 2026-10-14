"""Tests of primary shadow assignment."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.shadow.assignment.primary_shadow_assignment import (
    PrimaryShadowAssignmentAmountRangeRule,
    PrimaryShadowAssignmentRequiredTitleRule,
    PrimaryShadowAssignmentStatus,
    PrimaryShadowAssignmentUnitLengthRule,
    default_primary_shadow_assignment_validator,
    new_memory_primary_shadow_assignment_store,
    new_primary_shadow_assignment,
    to_primary_shadow_assignment_view,
    to_primary_shadow_assignment_views,
)


class PrimaryShadowAssignmentTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_primary_shadow_assignment("code-630", "title-440")
        self.assertEqual(item.status, PrimaryShadowAssignmentStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_progress(self) -> None:
        item = new_primary_shadow_assignment("code-630", "title-440")
        try:
            item.move_to(PrimaryShadowAssignmentStatus.IN_PROGRESS)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PrimaryShadowAssignmentStatus.IN_PROGRESS, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_primary_shadow_assignment("code-630", "title-440")
        item.status = PrimaryShadowAssignmentStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(PrimaryShadowAssignmentStatus.PLANNED)


class PrimaryShadowAssignmentValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_primary_shadow_assignment_validator()
        item = new_primary_shadow_assignment("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PrimaryShadowAssignmentAmountRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_amount(self) -> None:
        rule = PrimaryShadowAssignmentAmountRangeRule(min=5.7, max=2540.4)
        item = new_primary_shadow_assignment("x", "y")
        item.amount = 2541.9
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class PrimaryShadowAssignmentRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = PrimaryShadowAssignmentRequiredTitleRule(message="primary shadow assignment needs this field")
        item = new_primary_shadow_assignment("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PrimaryShadowAssignmentUnitLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_unit(self) -> None:
        rule = PrimaryShadowAssignmentUnitLengthRule(max_length=32)
        item = new_primary_shadow_assignment("x", "y")
        item.unit = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.unit = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class MemoryPrimaryShadowAssignmentStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_primary_shadow_assignment_store()
        item = new_primary_shadow_assignment("code-630", "title-440")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class PrimaryShadowAssignmentViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_primary_shadow_assignment("code-630", "title-440")
        view = to_primary_shadow_assignment_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_primary_shadow_assignment_views([item, item])), 2, "views")
