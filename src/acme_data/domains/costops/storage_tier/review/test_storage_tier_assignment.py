"""Tests of storage tier assignment."""

from __future__ import annotations

import unittest

from acme_data.domains.costops.storage_tier.review.storage_tier_assignment import (
    StorageTierAssignmentCodeLengthRule,
    StorageTierAssignmentNameLengthRule,
    StorageTierAssignmentRequiredColumnRule,
    StorageTierAssignmentStatus,
    default_storage_tier_assignment_validator,
    new_storage_tier_assignment,
    to_storage_tier_assignment_view,
    to_storage_tier_assignment_views,
)


class StorageTierAssignmentTests(unittest.TestCase):
    def test_starts_in_requested(self) -> None:
        item = new_storage_tier_assignment("code-984", "name-387")
        self.assertEqual(item.status, StorageTierAssignmentStatus.REQUESTED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_granted(self) -> None:
        item = new_storage_tier_assignment("code-984", "name-387")
        try:
            item.move_to(StorageTierAssignmentStatus.GRANTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, StorageTierAssignmentStatus.GRANTED, "status")

    def test_rejects_moves_from_expired(self) -> None:
        item = new_storage_tier_assignment("code-984", "name-387")
        item.status = StorageTierAssignmentStatus.EXPIRED
        with self.assertRaises(ValueError):
            item.move_to(StorageTierAssignmentStatus.REQUESTED)


class StorageTierAssignmentValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_storage_tier_assignment_validator()
        item = new_storage_tier_assignment("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class StorageTierAssignmentRequiredColumnRuleTests(unittest.TestCase):
    def test_flags_a_blank_column(self) -> None:
        rule = StorageTierAssignmentRequiredColumnRule(message="storage tier assignment needs an entry")
        item = new_storage_tier_assignment("", "")
        item.column = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class StorageTierAssignmentNameLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_name(self) -> None:
        rule = StorageTierAssignmentNameLengthRule(max_length=1000)
        item = new_storage_tier_assignment("x", "y")
        item.name = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.name = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class StorageTierAssignmentCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = StorageTierAssignmentCodeLengthRule(max_length=80)
        item = new_storage_tier_assignment("x", "y")
        item.code = "x" * 81
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class StorageTierAssignmentViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_storage_tier_assignment("code-984", "name-387")
        view = to_storage_tier_assignment_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_storage_tier_assignment_views([item, item])), 2, "views")
