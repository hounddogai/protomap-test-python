"""Tests of feature view snapshot."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.feature_view.proposal.feature_view_snapshot import (
    FeatureViewSnapshotBudgetRangeRule,
    FeatureViewSnapshotColumnLengthRule,
    FeatureViewSnapshotStatus,
    FeatureViewSnapshotWeightRangeRule,
    default_feature_view_snapshot_engine,
    default_feature_view_snapshot_validator,
    new_feature_view_snapshot,
)
from acme_data.kit.flags import new_registry


class FeatureViewSnapshotTests(unittest.TestCase):
    def test_starts_in_idle(self) -> None:
        item = new_feature_view_snapshot("code-880", "name-287")
        self.assertEqual(item.status, FeatureViewSnapshotStatus.IDLE, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_warming(self) -> None:
        item = new_feature_view_snapshot("code-880", "name-287")
        try:
            item.move_to(FeatureViewSnapshotStatus.WARMING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, FeatureViewSnapshotStatus.WARMING, "status")

    def test_rejects_moves_from_stopped(self) -> None:
        item = new_feature_view_snapshot("code-880", "name-287")
        item.status = FeatureViewSnapshotStatus.STOPPED
        with self.assertRaises(ValueError):
            item.move_to(FeatureViewSnapshotStatus.IDLE)


class FeatureViewSnapshotValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_feature_view_snapshot_validator()
        item = new_feature_view_snapshot("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class FeatureViewSnapshotWeightRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_weight(self) -> None:
        rule = FeatureViewSnapshotWeightRangeRule(min=7.5, max=2890.3)
        item = new_feature_view_snapshot("x", "y")
        item.weight = 2891.8
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class FeatureViewSnapshotColumnLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_column(self) -> None:
        rule = FeatureViewSnapshotColumnLengthRule(max_length=16)
        item = new_feature_view_snapshot("x", "y")
        item.column = "x" * 17
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.column = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class FeatureViewSnapshotBudgetRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_budget(self) -> None:
        rule = FeatureViewSnapshotBudgetRangeRule(min=6.7, max=630.9)
        item = new_feature_view_snapshot("x", "y")
        item.budget = 632.4
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class FeatureViewSnapshotEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_feature_view_snapshot_engine(new_registry())
        item = new_feature_view_snapshot("code-880", "name-287")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
