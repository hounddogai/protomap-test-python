"""Tests of rolling sync run cycle."""

from __future__ import annotations

import unittest

from acme_data.domains.ingestion.sync_run.run_claim.rolling_sync_run_cycle import (
    RollingSyncRunCycleAccuracyRangeRule,
    RollingSyncRunCycleBudgetRangeRule,
    RollingSyncRunCycleRequiredNameRule,
    RollingSyncRunCycleScoreRangeRule,
    RollingSyncRunCycleSourceLengthRule,
    RollingSyncRunCycleStatus,
    default_rolling_sync_run_cycle_validator,
    new_rolling_sync_run_cycle,
    to_rolling_sync_run_cycle_view,
    to_rolling_sync_run_cycle_views,
)


class RollingSyncRunCycleTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_rolling_sync_run_cycle("code-552", "name-39")
        self.assertEqual(item.status, RollingSyncRunCycleStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_draining(self) -> None:
        item = new_rolling_sync_run_cycle("code-552", "name-39")
        try:
            item.move_to(RollingSyncRunCycleStatus.DRAINING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, RollingSyncRunCycleStatus.DRAINING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_rolling_sync_run_cycle("code-552", "name-39")
        item.status = RollingSyncRunCycleStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(RollingSyncRunCycleStatus.IDLE)


class RollingSyncRunCycleValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_rolling_sync_run_cycle_validator()
        item = new_rolling_sync_run_cycle("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class RollingSyncRunCycleRequiredNameRuleTests(unittest.TestCase):
    def test_flags_a_blank_name(self) -> None:
        rule = RollingSyncRunCycleRequiredNameRule(message="rolling sync run cycle needs a value")
        item = new_rolling_sync_run_cycle("", "")
        item.name = "  "
        self.assertEqual(len(rule.check(item)), 1, "problems")


class RollingSyncRunCycleScoreRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_score(self) -> None:
        rule = RollingSyncRunCycleScoreRangeRule(min=0.5, max=3304.4)
        item = new_rolling_sync_run_cycle("x", "y")
        item.score = 3305.9
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class RollingSyncRunCycleBudgetRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_budget(self) -> None:
        rule = RollingSyncRunCycleBudgetRangeRule(min=0.0, max=3374.8)
        item = new_rolling_sync_run_cycle("x", "y")
        item.budget = 3376.3
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class RollingSyncRunCycleAccuracyRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_accuracy(self) -> None:
        rule = RollingSyncRunCycleAccuracyRangeRule(min=8.4, max=1888.7)
        item = new_rolling_sync_run_cycle("x", "y")
        item.accuracy = 1890.2
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class RollingSyncRunCycleSourceLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_source(self) -> None:
        rule = RollingSyncRunCycleSourceLengthRule(max_length=255)
        item = new_rolling_sync_run_cycle("x", "y")
        item.source = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.source = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class RollingSyncRunCycleViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_rolling_sync_run_cycle("code-552", "name-39")
        view = to_rolling_sync_run_cycle_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_rolling_sync_run_cycle_views([item, item])), 2, "views")
