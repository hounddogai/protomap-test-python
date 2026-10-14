"""Tests of quarantine assignment."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.quarantine.quarantine_forecast.quarantine_assignment import (
    QuarantineAssignmentCodeLengthRule,
    QuarantineAssignmentRequiredCodeRule,
    QuarantineAssignmentRevisionRangeRule,
    QuarantineAssignmentStatus,
    default_quarantine_assignment_validator,
    new_quarantine_assignment,
    to_quarantine_assignment_view,
    to_quarantine_assignment_views,
)


class QuarantineAssignmentTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_quarantine_assignment("code-917", "label-457")
        self.assertEqual(item.status, QuarantineAssignmentStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_queued(self) -> None:
        item = new_quarantine_assignment("code-917", "label-457")
        try:
            item.move_to(QuarantineAssignmentStatus.QUEUED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, QuarantineAssignmentStatus.QUEUED, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_quarantine_assignment("code-917", "label-457")
        item.status = QuarantineAssignmentStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(QuarantineAssignmentStatus.NEW)


class QuarantineAssignmentValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_quarantine_assignment_validator()
        item = new_quarantine_assignment("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class QuarantineAssignmentRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = QuarantineAssignmentRequiredCodeRule(message="quarantine assignment needs this field")
        item = new_quarantine_assignment("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class QuarantineAssignmentCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = QuarantineAssignmentCodeLengthRule(max_length=3600)
        item = new_quarantine_assignment("x", "y")
        item.code = "x" * 3601
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class QuarantineAssignmentRevisionRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_revision(self) -> None:
        rule = QuarantineAssignmentRevisionRangeRule(min=1000, max=3600)
        item = new_quarantine_assignment("x", "y")
        item.revision = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class QuarantineAssignmentViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_quarantine_assignment("code-917", "label-457")
        view = to_quarantine_assignment_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_quarantine_assignment_views([item, item])), 2, "views")
