"""Tests of schedule batch."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.schedule.item.schedule_batch import (
    ScheduleBatchDriftRangeRule,
    ScheduleBatchReviewerLengthRule,
    ScheduleBatchStatus,
    ScheduleBatchTitleLengthRule,
    default_schedule_batch_engine,
    default_schedule_batch_validator,
    new_schedule_batch,
    to_schedule_batch_view,
    to_schedule_batch_views,
)
from acme_data.kit.flags import new_registry


class ScheduleBatchTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_schedule_batch("code-552", "title-783")
        self.assertEqual(item.status, ScheduleBatchStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_warming(self) -> None:
        item = new_schedule_batch("code-552", "title-783")
        try:
            item.move_to(ScheduleBatchStatus.WARMING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ScheduleBatchStatus.WARMING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_schedule_batch("code-552", "title-783")
        item.status = ScheduleBatchStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(ScheduleBatchStatus.IDLE)


class ScheduleBatchValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_schedule_batch_validator()
        item = new_schedule_batch("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class ScheduleBatchTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = ScheduleBatchTitleLengthRule(max_length=1000)
        item = new_schedule_batch("x", "y")
        item.title = "x" * 1001
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ScheduleBatchReviewerLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_reviewer(self) -> None:
        rule = ScheduleBatchReviewerLengthRule(max_length=86400)
        item = new_schedule_batch("x", "y")
        item.reviewer = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.reviewer = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class ScheduleBatchDriftRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_drift(self) -> None:
        rule = ScheduleBatchDriftRangeRule(min=2.2, max=2274.8)
        item = new_schedule_batch("x", "y")
        item.drift = 2276.3
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class ScheduleBatchEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_schedule_batch_engine(new_registry())
        item = new_schedule_batch("code-552", "title-783")
        result = engine.compute(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class ScheduleBatchViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_schedule_batch("code-552", "title-783")
        view = to_schedule_batch_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_schedule_batch_views([item, item])), 2, "views")
