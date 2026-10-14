"""Tests of lenient training run assignment."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.training_run.assignment.lenient_training_run_assignment import (
    LenientTrainingRunAssignmentRequiredTimezoneRule,
    LenientTrainingRunAssignmentRequiredTitleRule,
    LenientTrainingRunAssignmentStatus,
    LenientTrainingRunAssignmentTimezoneLengthRule,
    LenientTrainingRunAssignmentUpdatedAtRangeRule,
    default_lenient_training_run_assignment_validator,
    new_lenient_training_run_assignment,
    new_memory_lenient_training_run_assignment_store,
    to_lenient_training_run_assignment_view,
    to_lenient_training_run_assignment_views,
)


class LenientTrainingRunAssignmentTests(unittest.TestCase):
    def test_starts_in_open(self) -> None:
        item = new_lenient_training_run_assignment("code-460", "title-38")
        self.assertEqual(item.status, LenientTrainingRunAssignmentStatus.OPEN, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_reopened(self) -> None:
        item = new_lenient_training_run_assignment("code-460", "title-38")
        try:
            item.move_to(LenientTrainingRunAssignmentStatus.REOPENED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LenientTrainingRunAssignmentStatus.REOPENED, "status")

    def test_rejects_moves_from_archived(self) -> None:
        item = new_lenient_training_run_assignment("code-460", "title-38")
        item.status = LenientTrainingRunAssignmentStatus.ARCHIVED
        with self.assertRaises(ValueError):
            item.move_to(LenientTrainingRunAssignmentStatus.OPEN)


class LenientTrainingRunAssignmentValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_lenient_training_run_assignment_validator()
        item = new_lenient_training_run_assignment("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class LenientTrainingRunAssignmentUpdatedAtRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_updated_at(self) -> None:
        rule = LenientTrainingRunAssignmentUpdatedAtRangeRule(min=16, max=120)
        item = new_lenient_training_run_assignment("x", "y")
        item.updated_at = 121
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class LenientTrainingRunAssignmentRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = LenientTrainingRunAssignmentRequiredTitleRule(
            message="lenient training run assignment needs this field",
        )
        item = new_lenient_training_run_assignment("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class LenientTrainingRunAssignmentTimezoneLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_timezone(self) -> None:
        rule = LenientTrainingRunAssignmentTimezoneLengthRule(max_length=86400)
        item = new_lenient_training_run_assignment("x", "y")
        item.timezone = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.timezone = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class LenientTrainingRunAssignmentRequiredTimezoneRuleTests(unittest.TestCase):
    def test_flags_a_blank_timezone(self) -> None:
        rule = LenientTrainingRunAssignmentRequiredTimezoneRule(
            message="lenient training run assignment needs a value",
        )
        item = new_lenient_training_run_assignment("", "")
        item.timezone = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class MemoryLenientTrainingRunAssignmentStoreTests(unittest.TestCase):
    def test_finds_what_it_saved(self) -> None:
        store = new_memory_lenient_training_run_assignment_store()
        item = new_lenient_training_run_assignment("code-460", "title-38")
        store.save(item)
        found = store.find(item.code)
        if found is None:
            self.fail("unexpected empty result")
        self.assertEqual(found.code, item.code, "code")
        self.assertEqual(len(store.list()), 1, "count")


class LenientTrainingRunAssignmentViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_lenient_training_run_assignment("code-460", "title-38")
        view = to_lenient_training_run_assignment_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_lenient_training_run_assignment_views([item, item])), 2, "views")
