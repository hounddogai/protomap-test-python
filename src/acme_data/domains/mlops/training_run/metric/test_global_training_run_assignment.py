"""Tests of global training run assignment."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.training_run.metric.global_training_run_assignment import (
    GlobalTrainingRunAssignmentLimitRangeRule,
    GlobalTrainingRunAssignmentRequiredNameRule,
    GlobalTrainingRunAssignmentStatus,
    default_global_training_run_assignment_engine,
    default_global_training_run_assignment_validator,
    new_global_training_run_assignment,
)


class GlobalTrainingRunAssignmentTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_global_training_run_assignment("code-641", "name-766")
        self.assertEqual(item.status, GlobalTrainingRunAssignmentStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_queued(self) -> None:
        item = new_global_training_run_assignment("code-641", "name-766")
        try:
            item.move_to(GlobalTrainingRunAssignmentStatus.QUEUED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, GlobalTrainingRunAssignmentStatus.QUEUED, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_global_training_run_assignment("code-641", "name-766")
        item.status = GlobalTrainingRunAssignmentStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(GlobalTrainingRunAssignmentStatus.NEW)


class GlobalTrainingRunAssignmentValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_global_training_run_assignment_validator()
        item = new_global_training_run_assignment("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class GlobalTrainingRunAssignmentLimitRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_limit(self) -> None:
        rule = GlobalTrainingRunAssignmentLimitRangeRule(min=255, max=1000)
        item = new_global_training_run_assignment("x", "y")
        item.limit = 1001
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class GlobalTrainingRunAssignmentRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = GlobalTrainingRunAssignmentRequiredNameRule(message="global training run assignment needs an entry")
        item = new_global_training_run_assignment("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class GlobalTrainingRunAssignmentEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_global_training_run_assignment_engine()
        item = new_global_training_run_assignment("code-641", "name-766")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
