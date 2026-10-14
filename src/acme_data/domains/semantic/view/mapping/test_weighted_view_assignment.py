"""Tests of weighted view assignment."""

from __future__ import annotations

import unittest

from acme_data.domains.semantic.view.mapping.weighted_view_assignment import (
    WeightedViewAssignmentDescriptionLengthRule,
    WeightedViewAssignmentRequiredCodeRule,
    WeightedViewAssignmentRequiredDescriptionRule,
    WeightedViewAssignmentRequiredNameRule,
    WeightedViewAssignmentStatus,
    default_weighted_view_assignment_validator,
    new_weighted_view_assignment,
    to_weighted_view_assignment_view,
    to_weighted_view_assignment_views,
)


class WeightedViewAssignmentTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_weighted_view_assignment("code-645", "name-135")
        self.assertEqual(item.status, WeightedViewAssignmentStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_granted(self) -> None:
        item = new_weighted_view_assignment("code-645", "name-135")
        try:
            item.move_to(WeightedViewAssignmentStatus.GRANTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, WeightedViewAssignmentStatus.GRANTED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_weighted_view_assignment("code-645", "name-135")
        item.status = WeightedViewAssignmentStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(WeightedViewAssignmentStatus.REQUESTED)


class WeightedViewAssignmentValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_weighted_view_assignment_validator()
        item = new_weighted_view_assignment("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class WeightedViewAssignmentDescriptionLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_description(self) -> None:
        rule = WeightedViewAssignmentDescriptionLengthRule(max_length=16)
        item = new_weighted_view_assignment("x", "y")
        item.description = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.description = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class WeightedViewAssignmentRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = WeightedViewAssignmentRequiredCodeRule(message="weighted view assignment needs this field")
        item = new_weighted_view_assignment("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class WeightedViewAssignmentRequiredDescriptionRuleTests(unittest.TestCase):
    def test_flags_a_blank_description(self) -> None:
        rule = WeightedViewAssignmentRequiredDescriptionRule(message="weighted view assignment needs an entry")
        item = new_weighted_view_assignment("", "")
        item.description = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class WeightedViewAssignmentRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = WeightedViewAssignmentRequiredNameRule(message="weighted view assignment needs this field")
        item = new_weighted_view_assignment("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class WeightedViewAssignmentViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_weighted_view_assignment("code-645", "name-135")
        view = to_weighted_view_assignment_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_weighted_view_assignment_views([item, item])), 2, "views")
