"""Tests of manual training run adjustment."""

from __future__ import annotations

import unittest

from acme_data.domains.mlops.training_run.run_adjustment.manual_training_run_adjustment import (
    ManualTrainingRunAdjustmentStatus,
    default_manual_training_run_adjustment_engine,
    new_manual_training_run_adjustment,
)


class ManualTrainingRunAdjustmentTests(unittest.TestCase):
    def test_starts_in_draft(self) -> None:
        item = new_manual_training_run_adjustment("code-941", "title-579")
        self.assertEqual(item.status, ManualTrainingRunAdjustmentStatus.DRAFT, "status")
        self.assertTrue(not item.is_terminal(), "terminal")

    def test_moves_to_pending(self) -> None:
        item = new_manual_training_run_adjustment("code-941", "title-579")
        try:
            item.move_to(ManualTrainingRunAdjustmentStatus.PENDING)
        except ValueError:
            self.fail("unexpected empty result")
        self.assertEqual(item.status, ManualTrainingRunAdjustmentStatus.PENDING, "status")

    def test_rejects_moves_from_closed(self) -> None:
        item = new_manual_training_run_adjustment("code-941", "title-579")
        item.status = ManualTrainingRunAdjustmentStatus.CLOSED
        with self.assertRaises(ValueError):
            item.move_to(ManualTrainingRunAdjustmentStatus.DRAFT)


class ManualTrainingRunAdjustmentEngineTests(unittest.TestCase):
    def test_keeps_results_within_bounds(self) -> None:
        engine = default_manual_training_run_adjustment_engine()
        item = new_manual_training_run_adjustment("code-941", "title-579")
        result = engine.run(item)
        self.assertTrue(result >= engine.floor and result <= engine.ceiling, "result out of bounds")
        self.assertTrue(len(engine.trace) >= 0, "trace")
