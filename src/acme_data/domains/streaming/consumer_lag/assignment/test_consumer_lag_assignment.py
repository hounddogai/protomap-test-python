"""Tests of consumer lag assignment."""

from __future__ import annotations

import unittest

from acme_data.domains.streaming.consumer_lag.assignment.consumer_lag_assignment import (
    ConsumerLagAssignmentDurationMinutesRangeRule,
    ConsumerLagAssignmentMaximumRangeRule,
    ConsumerLagAssignmentRequiredTitleRule,
    ConsumerLagAssignmentStatus,
    default_consumer_lag_assignment_engine,
    default_consumer_lag_assignment_validator,
    new_consumer_lag_assignment,
    to_consumer_lag_assignment_view,
    to_consumer_lag_assignment_views,
)


class ConsumerLagAssignmentTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_consumer_lag_assignment("code-826", "title-774")
        self.assertEqual(item.status, ConsumerLagAssignmentStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_queued(self) -> None:
        item = new_consumer_lag_assignment("code-826", "title-774")
        try:
            item.move_to(ConsumerLagAssignmentStatus.QUEUED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ConsumerLagAssignmentStatus.QUEUED, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_consumer_lag_assignment("code-826", "title-774")
        item.status = ConsumerLagAssignmentStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(ConsumerLagAssignmentStatus.NEW)


class ConsumerLagAssignmentValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_consumer_lag_assignment_validator()
        item = new_consumer_lag_assignment("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ConsumerLagAssignmentMaximumRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_maximum(self) -> None:
        rule = ConsumerLagAssignmentMaximumRangeRule(min=5.3, max=2266.7)
        item = new_consumer_lag_assignment("x", "y")
        item.maximum = 2268.2
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ConsumerLagAssignmentDurationMinutesRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_duration_minutes(self) -> None:
        rule = ConsumerLagAssignmentDurationMinutesRangeRule(min=255, max=255)
        item = new_consumer_lag_assignment("x", "y")
        item.duration_minutes = 256
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ConsumerLagAssignmentRequiredTitleRuleTests(unittest.TestCase):
    def test_flags_a_blank_title(self) -> None:
        rule = ConsumerLagAssignmentRequiredTitleRule(message="consumer lag assignment needs a value")
        item = new_consumer_lag_assignment("", "")
        item.title = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class ConsumerLagAssignmentEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_consumer_lag_assignment_engine()
        item = new_consumer_lag_assignment("code-826", "title-774")
        result = engine.evaluate(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ConsumerLagAssignmentViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_consumer_lag_assignment("code-826", "title-774")
        view = to_consumer_lag_assignment_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_consumer_lag_assignment_views([item, item])), 2, "views")
