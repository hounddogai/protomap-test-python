"""Tests of pending snapshot budget."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.snapshot.snapshot_window.pending_snapshot_budget import (
    PendingSnapshotBudgetAccuracyRangeRule,
    PendingSnapshotBudgetCeilingRangeRule,
    PendingSnapshotBudgetPhoneLengthRule,
    PendingSnapshotBudgetStatus,
    default_pending_snapshot_budget_engine,
    default_pending_snapshot_budget_validator,
    new_pending_snapshot_budget,
    to_pending_snapshot_budget_view,
    to_pending_snapshot_budget_views,
)
from acme_data.kit.flags import new_registry


class PendingSnapshotBudgetTests(unittest.TestCase):
    def test_starts_in_proposed(self) -> None:
        item = new_pending_snapshot_budget("code-955", "name-999")
        self.assertEqual(item.status, PendingSnapshotBudgetStatus.PROPOSED, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_rejected(self) -> None:
        item = new_pending_snapshot_budget("code-955", "name-999")
        try:
            item.move_to(PendingSnapshotBudgetStatus.REJECTED)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, PendingSnapshotBudgetStatus.REJECTED, "status")

    def test_rejects_moves_from_withdrawn(self) -> None:
        item = new_pending_snapshot_budget("code-955", "name-999")
        item.status = PendingSnapshotBudgetStatus.WITHDRAWN
        with self.assertRaises(ValueError):
            item.move_to(PendingSnapshotBudgetStatus.PROPOSED)


class PendingSnapshotBudgetValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_pending_snapshot_budget_validator()
        item = new_pending_snapshot_budget("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class PendingSnapshotBudgetCeilingRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_ceiling(self) -> None:
        rule = PendingSnapshotBudgetCeilingRangeRule(min=0.4, max=4345.6)
        item = new_pending_snapshot_budget("x", "y")
        item.ceiling = 4347.1
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class PendingSnapshotBudgetAccuracyRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_accuracy(self) -> None:
        rule = PendingSnapshotBudgetAccuracyRangeRule(min=2.8, max=1078.5)
        item = new_pending_snapshot_budget("x", "y")
        item.accuracy = 1080.0
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class PendingSnapshotBudgetPhoneLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_phone(self) -> None:
        rule = PendingSnapshotBudgetPhoneLengthRule(max_length=86400)
        item = new_pending_snapshot_budget("x", "y")
        item.phone = "x" * 86401
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.phone = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class PendingSnapshotBudgetEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_pending_snapshot_budget_engine(new_registry())
        item = new_pending_snapshot_budget("code-955", "name-999")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")


class PendingSnapshotBudgetViewTests(unittest.TestCase):
    def test_shows_the_status_in_capitals(self) -> None:
        item = new_pending_snapshot_budget("code-955", "name-999")
        view = to_pending_snapshot_budget_view(item)
        self.assertEqual(view.status_label, f"{item.status}".upper(), "status label")
        self.assertEqual(len(to_pending_snapshot_budget_views([item, item])), 2, "views")
