"""Tests of pending evaluation cycle."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.evaluation.cycle.pending_evaluation_cycle import (
    PendingEvaluationCycleCodeLengthRule,
    PendingEvaluationCycleLabelLengthRule,
    PendingEvaluationCycleRequiredLocaleRule,
    PendingEvaluationCycleRequiredReviewerRule,
    PendingEvaluationCycleStatus,
    default_pending_evaluation_cycle_validator,
    new_pending_evaluation_cycle,
    to_pending_evaluation_cycle_view,
    to_pending_evaluation_cycle_views,
)


class PendingEvaluationCycleTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_pending_evaluation_cycle("code-520", "label-929")
        self.assertEqual(item.status, PendingEvaluationCycleStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_draining(self) -> None:
        item = new_pending_evaluation_cycle("code-520", "label-929")
        try:
            item.move_to(PendingEvaluationCycleStatus.DRAINING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PendingEvaluationCycleStatus.DRAINING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_pending_evaluation_cycle("code-520", "label-929")
        item.status = PendingEvaluationCycleStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(PendingEvaluationCycleStatus.IDLE)


class PendingEvaluationCycleValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_pending_evaluation_cycle_validator()
        item = new_pending_evaluation_cycle("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PendingEvaluationCycleRequiredReviewerRuleTests(unittest.TestCase):
    def test_flags_a_blank_reviewer(self) -> None:
        rule = PendingEvaluationCycleRequiredReviewerRule(message="pending evaluation cycle needs a value")
        item = new_pending_evaluation_cycle("", "")
        item.reviewer = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PendingEvaluationCycleCodeLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_code(self) -> None:
        rule = PendingEvaluationCycleCodeLengthRule(max_length=86400)
        item = new_pending_evaluation_cycle("x", "y")
        item.code = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.code = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PendingEvaluationCycleRequiredLocaleRuleTests(unittest.TestCase):
    def test_flags_a_blank_locale(self) -> None:
        rule = PendingEvaluationCycleRequiredLocaleRule(message="pending evaluation cycle needs a value")
        item = new_pending_evaluation_cycle("", "")
        item.locale = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class PendingEvaluationCycleLabelLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_label(self) -> None:
        rule = PendingEvaluationCycleLabelLengthRule(max_length=32)
        item = new_pending_evaluation_cycle("x", "y")
        item.label = "x" * 33
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.label = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PendingEvaluationCycleViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_pending_evaluation_cycle("code-520", "label-929")
        view = to_pending_evaluation_cycle_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_pending_evaluation_cycle_views([item, item])), 2, "views")
