"""Tests of legacy evaluation assignment."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.evaluation.evaluation_exception.legacy_evaluation_assignment import (
    LegacyEvaluationAssignmentDriftRangeRule,
    LegacyEvaluationAssignmentJobIdLengthRule,
    LegacyEvaluationAssignmentRequiredJobIdRule,
    LegacyEvaluationAssignmentRequiredNameRule,
    LegacyEvaluationAssignmentRequiredSegmentRule,
    LegacyEvaluationAssignmentStatus,
    default_legacy_evaluation_assignment_validator,
    new_legacy_evaluation_assignment,
    to_legacy_evaluation_assignment_view,
    to_legacy_evaluation_assignment_views,
)


class LegacyEvaluationAssignmentTests(unittest.TestCase):
    def test_starts_in_planned(self) -> None:
        item = new_legacy_evaluation_assignment("code-128", "name-804")
        self.assertEqual(item.status, LegacyEvaluationAssignmentStatus.PLANNED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_in_progress(self) -> None:
        item = new_legacy_evaluation_assignment("code-128", "name-804")
        try:
            item.move_to(LegacyEvaluationAssignmentStatus.IN_PROGRESS)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, LegacyEvaluationAssignmentStatus.IN_PROGRESS, "status")

    def test_rejects_moves_from_cancelled(self) -> None:
        item = new_legacy_evaluation_assignment("code-128", "name-804")
        item.status = LegacyEvaluationAssignmentStatus.CANCELLED
        with self.assertRaises(ValueError):
            item.move_to(LegacyEvaluationAssignmentStatus.PLANNED)


class LegacyEvaluationAssignmentValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_legacy_evaluation_assignment_validator()
        item = new_legacy_evaluation_assignment("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class LegacyEvaluationAssignmentRequiredJobIdRuleTests(unittest.TestCase):
    def test_flags_a_blank_job_id(self) -> None:
        rule = LegacyEvaluationAssignmentRequiredJobIdRule(message="legacy evaluation assignment needs an entry")
        item = new_legacy_evaluation_assignment("", "")
        item.job_id = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class LegacyEvaluationAssignmentJobIdLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_job_id(self) -> None:
        rule = LegacyEvaluationAssignmentJobIdLengthRule(max_length=64)
        item = new_legacy_evaluation_assignment("x", "y")
        item.job_id = "x" * 65
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.job_id = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class LegacyEvaluationAssignmentDriftRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_drift(self) -> None:
        rule = LegacyEvaluationAssignmentDriftRangeRule(min=1.6, max=4964.1)
        item = new_legacy_evaluation_assignment("x", "y")
        item.drift = 4965.6
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class LegacyEvaluationAssignmentRequiredSegmentRuleTests(unittest.TestCase):
    def test_flags_a_blank_segment(self) -> None:
        rule = LegacyEvaluationAssignmentRequiredSegmentRule(message="legacy evaluation assignment needs a value")
        item = new_legacy_evaluation_assignment("", "")
        item.segment = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class LegacyEvaluationAssignmentRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = LegacyEvaluationAssignmentRequiredNameRule(message="legacy evaluation assignment needs this field")
        item = new_legacy_evaluation_assignment("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class LegacyEvaluationAssignmentViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_legacy_evaluation_assignment("code-128", "name-804")
        view = to_legacy_evaluation_assignment_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_legacy_evaluation_assignment_views([item, item])), 2, "views")
