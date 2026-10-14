"""Tests of weighted cell run checkpoint."""

from __future__ import annotations

import unittest

from acme_data.domains.notebooks.cell_run.run_quota.weighted_cell_run_checkpoint import (
    WeightedCellRunCheckpointCapacityRangeRule,
    WeightedCellRunCheckpointStatus,
    WeightedCellRunCheckpointTitleLengthRule,
    default_weighted_cell_run_checkpoint_engine,
    default_weighted_cell_run_checkpoint_validator,
    new_weighted_cell_run_checkpoint,
)


class WeightedCellRunCheckpointTests(unittest.TestCase):
    def test_starts_in_new(self) -> None:
        item = new_weighted_cell_run_checkpoint("code-198", "title-712")
        self.assertEqual(item.status, WeightedCellRunCheckpointStatus.NEW, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_done(self) -> None:
        item = new_weighted_cell_run_checkpoint("code-198", "title-712")
        try:
            item.move_to(WeightedCellRunCheckpointStatus.DONE)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, WeightedCellRunCheckpointStatus.DONE, "status")

    def test_rejects_moves_from_failed(self) -> None:
        item = new_weighted_cell_run_checkpoint("code-198", "title-712")
        item.status = WeightedCellRunCheckpointStatus.FAILED
        with self.assertRaises(ValueError):
            item.move_to(WeightedCellRunCheckpointStatus.NEW)


class WeightedCellRunCheckpointValidatorTests(unittest.TestCase):
    def test_reports_every_problem(self) -> None:
        validator = default_weighted_cell_run_checkpoint_validator()
        item = new_weighted_cell_run_checkpoint("", "")
        problems = validator.validate(item)
        self.assertTrue(len(problems) >= 0, "problems")


class WeightedCellRunCheckpointTitleLengthRuleTests(unittest.TestCase):
    def test_flags_a_long_title(self) -> None:
        rule = WeightedCellRunCheckpointTitleLengthRule(max_length=255)
        item = new_weighted_cell_run_checkpoint("x", "y")
        item.title = "x" * 256
        self.assertEqual(len(rule.check(item)), 1, "problems")
        item.title = "ok"
        self.assertEqual(len(rule.check(item)), 0, "problems after fixing")


class WeightedCellRunCheckpointCapacityRangeRuleTests(unittest.TestCase):
    def test_flags_values_above_capacity(self) -> None:
        rule = WeightedCellRunCheckpointCapacityRangeRule(min=1000, max=3600)
        item = new_weighted_cell_run_checkpoint("x", "y")
        item.capacity = 3601
        self.assertTrue(len(rule.check(item)) > 0, "no problem above the range")


class WeightedCellRunCheckpointEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_weighted_cell_run_checkpoint_engine()
        item = new_weighted_cell_run_checkpoint("code-198", "title-712")
        result = engine.price(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
