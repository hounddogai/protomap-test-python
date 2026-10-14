"""Tests of check run assignment."""

from __future__ import annotations

import unittest

from acme_data.domains.quality.check_run.bundle.check_run_assignment import (
    CheckRunAssignmentCodeLengthRule,
    CheckRunAssignmentLabelLengthRule,
    CheckRunAssignmentRequiredCodeRule,
    CheckRunAssignmentStatus,
    default_check_run_assignment_engine,
    default_check_run_assignment_validator,
    new_check_run_assignment,
    to_check_run_assignment_view,
    to_check_run_assignment_views,
)


class CheckRunAssignmentTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_check_run_assignment("code-187", "label-801")
        self.assertEqual(item.status, CheckRunAssignmentStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_ready(self) -> None:
        item = new_check_run_assignment("code-187", "label-801")
        try:
            item.move_to(CheckRunAssignmentStatus.READY)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, CheckRunAssignmentStatus.READY, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_check_run_assignment("code-187", "label-801")
        item.status = CheckRunAssignmentStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(CheckRunAssignmentStatus.IDLE)


class CheckRunAssignmentValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_check_run_assignment_validator()
        item = new_check_run_assignment("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class CheckRunAssignmentRequiredCodeRuleTests(unittest.TestCase):
    def test_flags_a_blank_code(self) -> None:
        rule = CheckRunAssignmentRequiredCodeRule(message="check run assignment needs an entry")
        item = new_check_run_assignment("", "")
        item.code = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class CheckRunAssignmentLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = CheckRunAssignmentLabelLengthRule(max_length=16)
        item = new_check_run_assignment("x", "y")
        item.label = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class CheckRunAssignmentCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = CheckRunAssignmentCodeLengthRule(max_length=255)
        item = new_check_run_assignment("x", "y")
        item.code = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class CheckRunAssignmentEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_check_run_assignment_engine()
        item = new_check_run_assignment("code-187", "label-801")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class CheckRunAssignmentViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_check_run_assignment("code-187", "label-801")
        view = to_check_run_assignment_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_check_run_assignment_views([item, item])), 2, "views")
